from __future__ import annotations

import contextlib
import hashlib
import os
import shutil
import tempfile
from io import StringIO
from pathlib import Path
from typing import Any
from unittest import mock

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings

from applications.models import ServiceApplication
from files.models import FileAsset
from imports import storage_journal
from imports.importers import LegacyImporter
from imports.sql_dump import (
    APPLICATION_COLUMNS,
    BANK_SLIP_COLUMNS,
    SEMESTER_COLUMNS,
    build_records,
    read_dump,
)
from payments.models import FeeRequirement
from terms.models import AcademicTerm


def _sql_literal(value: Any) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (int, float)):
        return str(value)
    text = str(value).replace("\\", "\\\\").replace("'", "\\'")
    return f"'{text}'"


def _insert(table: str, columns: list[str], rows: list[dict[str, Any]]) -> str:
    values = [
        "(" + ", ".join(_sql_literal(row.get(column)) for column in columns) + ")"
        for row in rows
    ]
    return f"INSERT INTO `{table}` VALUES {', '.join(values)};\n"


def _semester_row() -> dict[str, Any]:
    return {
        "id": 1,
        "year": 2025,
        "period": "1° Semestre",
        "started_at": "2025-03-01 00:00:00",
        "finished_at": "2025-07-01 00:00:00",
        "start_date_enrollments": "2025-02-01 00:00:00",
        "end_date_enrollments": "2025-02-28 00:00:00",
        "created_at": "2025-01-01 00:00:00",
        "updated_at": "2025-01-01 00:00:00",
    }


def _application_row(index: int, protocol: str) -> dict[str, Any]:
    return {
        "id": index,
        "semesterID": 1,
        "protocol": protocol,
        "projectResponsible": f"Pessoa {index}",
        "CPFCNPJ": f"1111111111{index}",
        "email": f"pessoa{index}@example.com",
        "serviceType": "Projeto",
        "status": "Aguardando pagamento",
        "created_at": "2025-03-01 10:00:00",
        "updated_at": "2025-03-01 10:00:00",
    }


def _bank_slip_row(index: int, fee_label: str) -> dict[str, Any]:
    return {
        "id": index,
        "applicationID": index,
        "relativoA": fee_label,
        "codigoIDBoleto": f"COD{index}",
        "dataVencimentoBoleto": "20/03/2025",
        "valorDocumento": 80.0,
        "valorDesconto": 0.0,
        "valorEfetivamentePago": 0.0,
        "statusBoletoBancario": "E",
        "manual_payment_confirmed": 0,
        "created_at": "2025-03-01 10:00:00",
        "updated_at": "2025-03-01 10:00:00",
    }


def _dump_with_fee_labels(labels: list[str]) -> str:
    applications = [
        _application_row(index, f"20000000{index}") for index in range(1, len(labels) + 1)
    ]
    slips = [
        _bank_slip_row(index, label) for index, label in enumerate(labels, start=1)
    ]
    return (
        _insert("semesters", SEMESTER_COLUMNS, [_semester_row()])
        + _insert("applications", APPLICATION_COLUMNS, applications)
        + _insert("bank_slips", BANK_SLIP_COLUMNS, slips)
    )


def _record(protocol: str = "200000001") -> dict[str, Any]:
    return {
        "protocol": protocol,
        "modality": "project",
        "researcher_name": "Pessoa Importada",
        "contact_email": f"{protocol}@example.com",
        "lifecycle_status": ServiceApplication.LifecycleStatus.AWAITING_PAYMENT,
        "term": {"year": 2025, "period": "first"},
    }


class LegacyImportAtomicityTests(TestCase):
    def setUp(self) -> None:
        self.media_root = tempfile.mkdtemp(prefix="cea-import-atomic-")
        self.override = override_settings(MEDIA_ROOT=self.media_root)
        self.override.enable()
        self._dumps: list[str] = []

    def tearDown(self) -> None:
        self.override.disable()
        for path in self._dumps:
            with contextlib.suppress(FileNotFoundError):
                os.unlink(path)
        shutil.rmtree(self.media_root, ignore_errors=True)

    def _write_dump(self, text: str) -> str:
        with tempfile.NamedTemporaryFile(
            "w", suffix=".sql", delete=False, encoding="utf-8"
        ) as handle:
            handle.write(text)
            self._dumps.append(handle.name)
            return handle.name

    def _attachment_record(self, protocol: str = "200000001") -> tuple[dict, str]:
        storage_root = tempfile.mkdtemp(prefix="cea-import-storage-")
        content = b"%PDF-1.4 conteudo importado"
        with open(os.path.join(storage_root, "documento.pdf"), "wb") as handle:
            handle.write(content)
        record = _record(protocol)
        record["attachments"] = [
            {
                "legacy_path": "documento.pdf",
                "original_filename": "documento.pdf",
                "content_type": "application/pdf",
            }
        ]
        return record, storage_root

    def test_CTN_013_falha_no_meio_do_registro_reverte_tudo_sem_abortar_lote(self):
        invalid = _record("200000001")
        invalid["payments"] = [
            {
                "method": "bank_slip",
                "state": "paid",
                "document_amount": "-10.00",
                "amount": "-10.00",
            }
        ]
        valid = _record("200000002")
        valid["payments"] = [
            {
                "method": "bank_slip",
                "state": "paid",
                "document_amount": "140.00",
                "amount": "140.00",
            }
        ]

        report = LegacyImporter().import_records([invalid, valid])

        self.assertTrue(report.errors)
        self.assertEqual(report.created_count, 1)
        self.assertEqual(
            list(
                ServiceApplication.all_objects.values_list("protocol", flat=True)
            ),
            ["200000002"],
        )
        self.assertEqual(FeeRequirement.objects.count(), 1)
        self.assertEqual(AcademicTerm.objects.count(), 1)

    def test_TST_IMP_101_falha_apos_criacao_de_arquivo_limpa_orfao(self):
        record, storage_root = self._attachment_record()
        original_save = default_storage.save

        def _save_then_fail(name, content, *args, **kwargs):
            if name == storage_journal.JOURNAL_KEY:
                return original_save(name, content, *args, **kwargs)
            original_save(name, content, *args, **kwargs)
            raise RuntimeError("falha simulada após gravar o arquivo")

        with mock.patch.object(default_storage, "save", side_effect=_save_then_fail):
            report = LegacyImporter(attachments_root=storage_root).import_records(
                [record]
            )

        self.assertTrue(report.errors)
        self.assertEqual(ServiceApplication.all_objects.count(), 0)
        self.assertEqual(FileAsset.objects.count(), 0)
        self.assertEqual(storage_journal.list_entries(), [])
        self.assertEqual(list(Path(self.media_root).rglob("documento.pdf")), [])

    def test_TST_IMP_102_primeiro_registro_com_taxa_invalida_nao_aborta_segundo(self):
        dump_path = self._write_dump(
            _dump_with_fee_labels(["Taxa Inventada", "Taxa de Inscrição"])
        )
        conversion_errors: list[dict[str, Any]] = []
        records = build_records(
            read_dump(dump_path), conversion_errors=conversion_errors
        )

        self.assertEqual([record["protocol"] for record in records], ["200000002"])
        self.assertEqual(len(conversion_errors), 1)
        self.assertEqual(conversion_errors[0]["protocol"], "200000001")
        self.assertEqual(conversion_errors[0]["fee_type"], "Taxa Inventada")

        output = StringIO()
        with self.assertRaises(CommandError):
            call_command(
                "import_legacy_sql",
                dump=dump_path,
                stdout=output,
            )
        self.assertIn("quarentena", output.getvalue())
        self.assertEqual(
            list(
                ServiceApplication.all_objects.values_list("protocol", flat=True)
            ),
            ["200000002"],
        )
        self.assertTrue(
            FeeRequirement.objects.filter(
                application__protocol="200000002", fee_type="application_fee"
            ).exists()
        )

    def test_TST_IMP_104_limpeza_inicial_remove_residuo_interrompido(self):
        storage_key = (
            "legacy_import/999999999/application_attachment/"
            "aaaaaaaaaaaaaaaa-residuo.pdf"
        )
        default_storage.save(storage_key, ContentFile(b"residuo"))
        storage_journal.register_pending(
            storage_key=storage_key, sha256="a" * 64, protocol="999999999"
        )

        removed = LegacyImporter()._cleanup_orphan_files()

        self.assertEqual(removed, 1)
        self.assertFalse(default_storage.exists(storage_key))
        self.assertEqual(storage_journal.list_entries(), [])

    def test_TST_IMP_105_update_regrava_mesma_chave_sem_duplicar_file_asset(self):
        record, storage_root = self._attachment_record()
        first = LegacyImporter(attachments_root=storage_root).import_records([record])
        self.assertEqual(first.errors, [])
        asset = FileAsset.objects.get()
        original_key = asset.storage_key
        checksum = hashlib.sha256(b"%PDF-1.4 conteudo importado").hexdigest()

        # Simula o registro revertido após a gravação: o arquivo e a intenção
        # ficam no storage, mas o metadado não existe mais no banco.
        FileAsset.objects.filter(pk=asset.pk).delete()
        storage_journal.register_pending(
            storage_key=original_key, sha256=checksum, protocol="200000001"
        )

        second = LegacyImporter(
            attachments_root=storage_root, update_existing=True
        ).import_records([record])

        self.assertEqual(second.errors, [])
        self.assertEqual(ServiceApplication.all_objects.count(), 1)
        self.assertEqual(FileAsset.objects.count(), 1)
        rebuilt = FileAsset.objects.get()
        self.assertEqual(rebuilt.storage_key, original_key)
        self.assertTrue(default_storage.exists(original_key))
