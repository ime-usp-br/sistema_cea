from typing import Any

from django.core.management.base import BaseCommand, CommandError

from ...importers import LegacyImporter
from ...services import format_conversion_error
from ...sql_dump import build_records, read_dump


class Command(BaseCommand):
    help = (
        "Importa o dump SQL (MariaDB) do sistema legado, preservando inscrições, "
        "catálogo, pagamentos, triagens, reuniões, eventos e arquivos."
    )

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "--dump",
            type=str,
            required=True,
            help="Caminho do arquivo .sql gerado pelo mysqldump/mariadb-dump.",
        )
        parser.add_argument(
            "--storage-root",
            type=str,
            default="",
            help=(
                "Diretório raiz dos arquivos legados. Se omitido, anexos e "
                "comprovantes são ignorados."
            ),
        )
        parser.add_argument(
            "--update",
            action="store_true",
            help=(
                "Atualiza inscrições importadas já existentes via upsert "
                "idempotente e não destrutivo."
            ),
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Valida e relata o lote sem gravar dados nem arquivos.",
        )
        parser.add_argument(
            "--limit",
            type=int,
            default=0,
            help="Limita a quantidade de inscrições processadas (para testes).",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        dump_path = options["dump"]
        dry_run = bool(options.get("dry_run"))
        try:
            dump = read_dump(dump_path)
        except FileNotFoundError as exc:
            raise CommandError(f"Dump não encontrado: {dump_path}") from exc

        build_errors: list[str] = []
        conversion_errors: list[dict[str, Any]] = []
        try:
            records = build_records(dump, conversion_errors=conversion_errors)
        except ValueError as exc:
            build_errors.append(str(exc))
            records = []
        limit = options.get("limit") or 0
        if limit > 0:
            records = records[:limit]

        importer = LegacyImporter(
            attachments_root=options.get("storage_root") or None,
            update_existing=bool(options.get("update")),
            dry_run=dry_run,
        )
        report = importer.import_records(records)

        if dry_run:
            self.stdout.write(
                self.style.WARNING(
                    f"DRY-RUN: {report.created_count} inscrição(ões) seriam "
                    "processadas; nenhum dado foi gravado."
                )
            )
        else:
            self.stdout.write(
                self.style.SUCCESS(
                    f"Inscrições processadas: {report.created_count}"
                )
            )
        for application in report.created:
            self.stdout.write(
                f"  - {application.protocol} ({application.get_modality_display()})"
            )
        conversion_messages = [
            format_conversion_error(error) for error in conversion_errors
        ]
        for error in [*build_errors, *conversion_messages, *report.errors]:
            self.stdout.write(self.style.ERROR(f"Erro: {error}"))
        for warning in report.warnings:
            self.stdout.write(self.style.WARNING(f"Aviso: {warning}"))
        for missing in report.missing_files:
            self.stdout.write(self.style.WARNING(f"Arquivo ausente: {missing}"))

        errors = [*build_errors, *conversion_messages, *report.errors]
        if errors and not dry_run:
            raise CommandError(
                f"Importação concluída com {len(errors)} erro(s) no lote; "
                "registros inválidos foram isolados."
            )
        if errors:
            self.stdout.write(
                self.style.WARNING("Dry-run concluído com erros reportados.")
            )
        else:
            self.stdout.write(self.style.SUCCESS("Importação concluída."))
