"""CTN-016 — Allowlist exata de hosts de dataset, DPA e egress (RGN-013).

Cobre: matching exato por host/porta (sem wildcard), recusa de host fora da
allowlist, exigência de DPA vigente por host, validação de DNS/egress e
consistência do inventário ``allowlist_dpa.csv`` com ``DATASET_ALLOWED_HOSTS``.
"""

from __future__ import annotations

import socket
import tempfile
from pathlib import Path
from unittest import mock

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from applications.models import ServiceApplication
from applications.services import ApplicationSubmissionService
from audits.forms import DatasetSubmissionForm
from audits.models import DatasetAuditSubmission
from audits.services import DatasetAuditError, DatasetAuditService, validate_external_url
from payments.models import FeeRequirement
from payments.services import ManualPaymentService, PaymentOrchestrationService
from terms.models import AcademicTerm
from users.models import User

MEDIA_ROOT = tempfile.mkdtemp(prefix="cea-ctn-allowlist-")

CSV_HEADER = "host,port,dpa_reference,dpa_valid_until,approver,approved_at\n"


def _dpa(
    reference: str = "DPA-2026-001",
    valid_until: str = "2099-12-31",
) -> dict[str, str]:
    return {
        "dpa_reference": reference,
        "dpa_valid_until": valid_until,
        "approver": "CEA",
        "approved_at": "2026-11-30",
    }


def _public_getaddrinfo(host, port, *args, **kwargs):
    return [
        (
            socket.AF_INET,
            socket.SOCK_STREAM,
            socket.IPPROTO_TCP,
            "",
            ("93.184.216.34", port or 443),
        )
    ]


@override_settings(MEDIA_ROOT=MEDIA_ROOT)
class DatasetAllowlistTests(TestCase):
    def setUp(self) -> None:
        self.candidate = User.objects.create_user(
            username="allow-candidate",
            email="allow-candidate@example.com",
            password="pass",
        )
        self.secretariat = User.objects.create_user(
            username="allow-secretariat",
            email="allow-secretariat@example.com",
            password="pass",
            role=User.Role.SECRETARIAT,
        )
        self.term = AcademicTerm.objects.create(year=2026, period="first")
        self.service = DatasetAuditService()

    def _create_project(self) -> ServiceApplication:
        return ApplicationSubmissionService().create_application(
            term=self.term,
            owner=self.candidate,
            modality="project",
            researcher_name="Pesquisadora Allowlist",
            contact_email="allowlist@example.com",
        )

    def _prepare_for_audit(self, application: ServiceApplication) -> None:
        fee = application.fee_requirements.get(
            fee_type=FeeRequirement.FeeType.APPLICATION_FEE
        )
        instrument = PaymentOrchestrationService().create_payment_instrument(
            fee_requirement=fee, method="pix", created_by=self.candidate
        )
        ManualPaymentService().confirm_manual_payment(
            instrument=instrument, confirmed_by=self.secretariat
        )
        application.refresh_from_db()
        application.lifecycle_status = (
            ServiceApplication.LifecycleStatus.AWAITING_AUDIT_SELECTION
        )
        application.dataset_audit_required = True
        application.save(
            update_fields=[
                "lifecycle_status",
                "dataset_audit_required",
                "updated_at",
            ]
        )
        self.service.select_for_audit(
            applications=[application], selected_by=self.secretariat
        )
        application.refresh_from_db()

    # CTN-016
    def test_CTN_016_host_fora_da_allowlist_e_recusado_no_envio(self) -> None:
        application = self._create_project()
        self._prepare_for_audit(application)
        with mock.patch(
            "audits.services._getaddrinfo", side_effect=_public_getaddrinfo
        ), self.assertRaises(DatasetAuditError) as context:
            self.service.submit_dataset(
                application=application,
                submitted_by=self.candidate,
                channel="external_link",
                external_url="https://host-nao-aprovado.example.net/dados",
                external_link_declaration=True,
                desidentification_declared=True,
            )
        self.assertIn("allowlist", str(context.exception).lower())
        self.assertEqual(DatasetAuditSubmission.objects.count(), 0)
        application.refresh_from_db()
        self.assertEqual(
            application.lifecycle_status,
            ServiceApplication.LifecycleStatus.AWAITING_DATASET_SUBMISSION,
        )

    # TST-AUD-ALLOW-001
    @override_settings(
        DATASET_ALLOWED_HOSTS={
            "sem-dpa.example.org:443": _dpa(reference=""),
        }
    )
    def test_TST_AUD_ALLOW_001_host_permitido_sem_dpa_e_recusado(self) -> None:
        with mock.patch(
            "audits.services._getaddrinfo", side_effect=_public_getaddrinfo
        ), self.assertRaises(DatasetAuditError) as context:
            validate_external_url("https://sem-dpa.example.org/dados")
        self.assertIn("DPA", str(context.exception))

    # TST-AUD-ALLOW-002
    @override_settings(
        DATASET_ALLOWED_HOSTS={
            "aprovado.example.org:443": _dpa(),
        }
    )
    def test_TST_AUD_ALLOW_002_host_fora_da_allowlist_e_recusado(self) -> None:
        with mock.patch(
            "audits.services._getaddrinfo", side_effect=_public_getaddrinfo
        ), self.assertRaisesRegex(DatasetAuditError, "allowlist"):
            validate_external_url("https://outro.example.org/dados")

    # TST-AUD-ALLOW-003
    @override_settings(
        DATASET_ALLOWED_HOSTS={
            "exato.example.org:443": _dpa(),
        }
    )
    def test_TST_AUD_ALLOW_003_matching_exato_sem_wildcard(self) -> None:
        with mock.patch(
            "audits.services._getaddrinfo", side_effect=_public_getaddrinfo
        ):
            self.assertEqual(
                validate_external_url("https://exato.example.org/dados"),
                "https://exato.example.org/dados",
            )
            with self.assertRaisesRegex(DatasetAuditError, "allowlist"):
                validate_external_url("https://sub.exato.example.org/dados")

    # TST-AUD-ALLOW-004
    @override_settings(
        DATASET_ALLOWED_HOSTS={
            "porta.example.org:8443": _dpa(),
        }
    )
    def test_TST_AUD_ALLOW_004_porta_precisa_corresponder_exatamente(self) -> None:
        with mock.patch(
            "audits.services._getaddrinfo", side_effect=_public_getaddrinfo
        ):
            with self.assertRaisesRegex(DatasetAuditError, "allowlist"):
                validate_external_url("https://porta.example.org/dados")
            self.assertEqual(
                validate_external_url("https://porta.example.org:8443/dados"),
                "https://porta.example.org:8443/dados",
            )

    # TST-AUD-ALLOW-005
    @override_settings(
        DATASET_ALLOWED_HOSTS={
            "vencido.example.org:443": _dpa(valid_until="2000-01-01"),
        }
    )
    def test_TST_AUD_ALLOW_005_dpa_vencido_e_recusado(self) -> None:
        with mock.patch(
            "audits.services._getaddrinfo", side_effect=_public_getaddrinfo
        ), self.assertRaisesRegex(DatasetAuditError, "vencido"):
            validate_external_url("https://vencido.example.org/dados")

    # TST-AUD-ALLOW-006
    @override_settings(
        DATASET_EGRESS_PROXY="",
        DATASET_ALLOWED_HOSTS={
            "rebind.example.org:443": _dpa(),
        },
    )
    def test_TST_AUD_ALLOW_006_dns_privado_e_recusado(self) -> None:
        private = [
            (
                socket.AF_INET,
                socket.SOCK_STREAM,
                socket.IPPROTO_TCP,
                "",
                ("10.0.0.5", 443),
            )
        ]
        with mock.patch(
            "audits.services._getaddrinfo", return_value=private
        ), self.assertRaisesRegex(DatasetAuditError, "interno"):
            validate_external_url("https://rebind.example.org/dados")

    # TST-AUD-ALLOW-007
    @override_settings(
        APP_ENV="homolog",
        DATASET_EGRESS_PROXY="",
        DATASET_ALLOWED_HOSTS={
            "egress.example.org:443": _dpa(),
        },
    )
    def test_TST_AUD_ALLOW_007_egress_exige_proxy_em_homolog(self) -> None:
        with mock.patch(
            "audits.services._getaddrinfo", side_effect=_public_getaddrinfo
        ), self.assertRaisesRegex(DatasetAuditError, "DATASET_EGRESS_PROXY"):
            validate_external_url("https://egress.example.org/dados")
        with override_settings(DATASET_EGRESS_PROXY="http://egress.test:3128"), mock.patch(
            "audits.services._getaddrinfo",
            side_effect=_public_getaddrinfo,
        ):
            self.assertEqual(
                validate_external_url("https://egress.example.org/dados"),
                "https://egress.example.org/dados",
            )

    # TST-AUD-ALLOW-008
    def test_TST_AUD_ALLOW_008_formulario_associa_erro_ao_campo_url(self) -> None:
        form = DatasetSubmissionForm(
            data={
                "channel": DatasetAuditSubmission.Channel.EXTERNAL_LINK.value,
                "external_url": "https://fora-da-allowlist.example.net/dados",
                "external_link_declaration": "on",
                "desidentification_declared": "on",
            }
        )
        self.assertFalse(form.is_valid())
        self.assertIn("external_url", form.errors)
        self.assertIn("allowlist", str(form.errors["external_url"][0]).lower())

    # TST-AUD-ALLOW-009
    @override_settings(
        DATASET_ALLOWED_HOSTS={
            "inventario.example.org:443": _dpa(reference="DPA-INV-001"),
        }
    )
    def test_TST_AUD_ALLOW_009_comando_strict_aceita_csv_consistente(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "allowlist_dpa.csv"
            path.write_text(
                CSV_HEADER
                + "inventario.example.org,443,DPA-INV-001,2099-12-31,CEA,2026-11-30\n",
                encoding="utf-8",
            )
            call_command(
                "check_dataset_allowlist", "--strict", "--csv", str(path)
            )

    # TST-AUD-ALLOW-010
    @override_settings(
        DATASET_ALLOWED_HOSTS={
            "inventario.example.org:443": _dpa(reference="DPA-INV-001"),
            "ausente.example.org:443": _dpa(reference="DPA-AUSENTE"),
        }
    )
    def test_TST_AUD_ALLOW_010_comando_strict_falha_quando_csv_diverge(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "allowlist_dpa.csv"
            path.write_text(
                CSV_HEADER
                + "inventario.example.org,443,DPA-INV-001,2099-12-31,CEA,2026-11-30\n",
                encoding="utf-8",
            )
            with self.assertRaises(CommandError):
                call_command(
                    "check_dataset_allowlist", "--strict", "--csv", str(path)
                )

    # TST-AUD-ALLOW-011
    @override_settings(
        DATASET_ALLOWED_HOSTS={
            "sem-dpa.example.org:443": _dpa(reference=""),
        }
    )
    def test_TST_AUD_ALLOW_011_comando_strict_recusa_dpa_ausente(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "allowlist_dpa.csv"
            path.write_text(
                CSV_HEADER
                + "sem-dpa.example.org,443,,2099-12-31,CEA,2026-11-30\n",
                encoding="utf-8",
            )
            with self.assertRaises(CommandError):
                call_command(
                    "check_dataset_allowlist", "--strict", "--csv", str(path)
                )
