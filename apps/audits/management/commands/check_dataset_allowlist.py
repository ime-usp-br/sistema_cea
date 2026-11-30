"""Valida a allowlist exata de hosts de dataset contra o inventário DPA.

O inventário canônico é ``docs/privacidade/allowlist_dpa.csv``. O comando
compara cada registro com ``settings.DATASET_ALLOWED_HOSTS`` e falha (modo
``--strict``) quando há divergência ou registro de DPA inválido (RGN-013).
"""

from __future__ import annotations

import csv
from datetime import date
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

REQUIRED_COLUMNS = (
    "host",
    "port",
    "dpa_reference",
    "dpa_valid_until",
    "approver",
    "approved_at",
)


class Command(BaseCommand):
    help = "Valida DATASET_ALLOWED_HOSTS contra docs/privacidade/allowlist_dpa.csv."

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "--strict",
            action="store_true",
            help="Falha quando CSV e settings divergem ou o DPA é inválido.",
        )
        parser.add_argument(
            "--csv",
            default=None,
            help="Caminho alternativo do inventário CSV.",
        )

    def handle(self, *args, **options) -> None:
        csv_path = (
            Path(options["csv"])
            if options.get("csv")
            else Path(settings.BASE_DIR) / "docs" / "privacidade" / "allowlist_dpa.csv"
        )
        rows = self._read_inventory(csv_path)
        errors = self._validate_rows(rows)
        errors.extend(self._compare_with_settings(rows))
        if errors:
            message = " ".join(errors)
            if options["strict"]:
                raise CommandError(message)
            self.stderr.write(self.style.WARNING(message))
            return
        self.stdout.write(
            self.style.SUCCESS(
                f"Allowlist de dataset consistente ({len(rows)} host(s))."
            )
        )

    def _read_inventory(self, path: Path) -> dict[str, dict[str, str]]:
        if not path.exists():
            raise CommandError(f"Inventário de allowlist não encontrado: {path}")
        rows: dict[str, dict[str, str]] = {}
        with path.open(newline="", encoding="utf-8") as handle:
            reader = csv.DictReader(handle)
            fieldnames = reader.fieldnames or []
            missing = [column for column in REQUIRED_COLUMNS if column not in fieldnames]
            if missing:
                raise CommandError(
                    "allowlist_dpa.csv sem colunas obrigatórias: "
                    + ", ".join(missing)
                )
            for raw in reader:
                host = (raw.get("host") or "").strip().lower()
                port = (raw.get("port") or "").strip()
                if not host and not port:
                    continue
                key = f"{host}:{port}"
                if key in rows:
                    raise CommandError(f"Host duplicado em allowlist_dpa.csv: {key}")
                rows[key] = {
                    "dpa_reference": (raw.get("dpa_reference") or "").strip(),
                    "dpa_valid_until": (raw.get("dpa_valid_until") or "").strip(),
                    "approver": (raw.get("approver") or "").strip(),
                    "approved_at": (raw.get("approved_at") or "").strip(),
                }
        return rows

    def _validate_rows(self, rows: dict[str, dict[str, str]]) -> list[str]:
        errors: list[str] = []
        for key, meta in rows.items():
            host, _, raw_port = key.rpartition(":")
            if not host or not raw_port.isdigit() or not 1 <= int(raw_port) <= 65535:
                errors.append(f"Entrada inválida host:porta em CSV: {key}.")
            if not meta["dpa_reference"]:
                errors.append(f"CSV {key} sem dpa_reference.")
            try:
                valid_until = date.fromisoformat(meta["dpa_valid_until"])
            except ValueError:
                errors.append(f"CSV {key} com dpa_valid_until inválido.")
            else:
                if valid_until <= date.today():
                    errors.append(f"CSV {key} com DPA vencido.")
            if not meta["approver"]:
                errors.append(f"CSV {key} sem aprovador.")
            if not meta["approved_at"]:
                errors.append(f"CSV {key} sem data de aprovação.")
        return errors

    def _compare_with_settings(self, rows: dict[str, dict[str, str]]) -> list[str]:
        settings_map = getattr(settings, "DATASET_ALLOWED_HOSTS", {}) or {}
        errors: list[str] = []
        for key in sorted(set(rows) - set(settings_map)):
            errors.append(f"{key} está no CSV mas não em DATASET_ALLOWED_HOSTS.")
        for key in sorted(set(settings_map) - set(rows)):
            errors.append(f"{key} está em DATASET_ALLOWED_HOSTS mas não no CSV.")
        for key in sorted(set(rows) & set(settings_map)):
            csv_meta = rows[key]
            env_meta = settings_map[key]
            for field in ("dpa_reference", "dpa_valid_until"):
                if (env_meta.get(field) or "").strip() != csv_meta[field]:
                    errors.append(
                        f"{key} diverge em {field} entre settings e CSV."
                    )
        return errors
