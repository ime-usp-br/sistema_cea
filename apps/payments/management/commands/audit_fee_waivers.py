"""Auditoria de isenções de taxa (INV-001/ETP-002).

Detecta isenções inconsistentes sem normalizá-las às cegas:

- ``is_waived=True`` sem registro ``FeeWaiver``;
- ``is_waived=True`` com ``amount`` diferente de ``0.00``;
- registro ``FeeWaiver`` cuja taxa não está marcada como isenta.

Com ``--strict`` o comando retorna código diferente de zero quando há
inconsistências. ``--quarantine`` grava um relatório JSON auditável com os IDs
afetados, que pode ser tratado manualmente antes da migração de constraint.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

from django.core.management.base import BaseCommand, CommandError

from payments.models import FeeRequirement, FeeWaiver


class Command(BaseCommand):
    help = "Audita isenções de taxa e segrega registros inconsistentes em quarentena."

    def add_arguments(self, parser: Any) -> None:
        parser.add_argument(
            "--strict",
            action="store_true",
            help="Retorna código diferente de zero quando houver inconsistências.",
        )
        parser.add_argument(
            "--quarantine",
            metavar="ARQUIVO",
            help="Grava a quarentena auditável em JSON no caminho informado.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        entries: list[dict[str, Any]] = []

        waived_fees = FeeRequirement.objects.filter(is_waived=True).select_related(
            "application"
        )
        for fee in waived_fees:
            issues: list[str] = []
            waiver = FeeWaiver.objects.filter(fee_requirement=fee).first()
            if waiver is None:
                issues.append("missing_fee_waiver")
            if Decimal(fee.amount) != Decimal("0.00"):
                issues.append("nonzero_amount")
            if issues:
                entries.append(
                    {
                        "fee_requirement_id": fee.pk,
                        "application_id": fee.application_id,
                        "protocol": fee.application.protocol,
                        "fee_type": fee.fee_type,
                        "is_waived": fee.is_waived,
                        "amount": str(fee.amount),
                        "base_amount": str(fee.base_amount),
                        "adjustment_amount": str(fee.adjustment_amount),
                        "waiver_id": waiver.pk if waiver is not None else None,
                        "issues": issues,
                    }
                )

        orphan_waivers = FeeWaiver.objects.exclude(
            fee_requirement__is_waived=True
        ).select_related("fee_requirement__application")
        for waiver in orphan_waivers:
            fee = waiver.fee_requirement
            entries.append(
                {
                    "fee_requirement_id": fee.pk,
                    "application_id": fee.application_id,
                    "protocol": fee.application.protocol,
                    "fee_type": fee.fee_type,
                    "is_waived": fee.is_waived,
                    "amount": str(fee.amount),
                    "base_amount": str(fee.base_amount),
                    "adjustment_amount": str(fee.adjustment_amount),
                    "waiver_id": waiver.pk,
                    "issues": ["waiver_without_is_waived"],
                }
            )

        if options.get("quarantine"):
            path = Path(options["quarantine"])
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                json.dumps(
                    {
                        "inconsistency_count": len(entries),
                        "entries": entries,
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            self.stdout.write(f"Quarentena gravada em {path}.")

        if not entries:
            self.stdout.write(
                self.style.SUCCESS("Nenhuma isenção inconsistente encontrada.")
            )
            return

        ids = ", ".join(str(item["fee_requirement_id"]) for item in entries)
        self.stdout.write(
            self.style.WARNING(
                f"{len(entries)} isenção(ões) inconsistente(s): taxa(s) {ids}."
            )
        )
        if options.get("strict"):
            raise CommandError(
                "Isenções inconsistentes encontradas; a normalização exige "
                "tratamento auditável em quarentena."
            )
