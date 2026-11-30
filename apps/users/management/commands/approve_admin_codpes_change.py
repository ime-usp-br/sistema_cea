"""Cria a aprovação com segundo fator para alteração de ``ADMIN_CODPES``."""

from __future__ import annotations

import hmac
from datetime import timedelta

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from users.models import AdminCodpesApproval, SecurityAccessLog, User
from users.security import hash_token, log_security_event


class Command(BaseCommand):
    help = (
        "Registra AdminCodpesApproval (segundo fator) para um codpes de "
        "ADMIN_CODPES. Sem aprovação ativa o login não promove o usuário."
    )

    def add_arguments(self, parser):
        parser.add_argument("--codpes", type=int, required=True)
        parser.add_argument(
            "--approver",
            required=True,
            help="Administrador aprovador (codpes, username, e-mail ou id).",
        )
        parser.add_argument(
            "--second-factor-kind",
            required=True,
            choices=[choice.value for choice in AdminCodpesApproval.SecondFactorKind],
        )
        parser.add_argument("--second-factor-token", required=True)
        parser.add_argument(
            "--ttl-hours",
            type=int,
            default=None,
            help="Validade da aprovação em horas (padrão: settings).",
        )
        parser.add_argument("--reason", default="")

    def handle(self, *args, **options):
        codpes: int = options["codpes"]
        approver = self._resolve_approver(options["approver"])
        if approver.codpes == codpes:
            raise CommandError(
                "O aprovador deve ser distinto do candidato à promoção."
            )
        target = User.objects.filter(codpes=codpes).first()
        if target is not None and target.pk == approver.pk:
            raise CommandError(
                "O aprovador deve ser distinto do candidato à promoção."
            )

        kind = options["second_factor_kind"]
        token = options["second_factor_token"]
        if not token:
            raise CommandError("--second-factor-token é obrigatório.")

        second_factor_hash, payload_hash = self._factor_hashes(
            kind=kind, token=token, codpes=codpes, approver=approver
        )
        ttl_hours = options["ttl_hours"] or int(
            getattr(settings, "ADMIN_CODPES_APPROVAL_TTL_HOURS", 72)
        )
        if ttl_hours <= 0:
            raise CommandError("--ttl-hours deve ser positivo.")

        now = timezone.now()
        with transaction.atomic():
            if kind == AdminCodpesApproval.SecondFactorKind.ADMIN_TOKEN and (
                AdminCodpesApproval.objects.filter(
                    second_factor_kind=kind,
                    second_factor_hash=second_factor_hash,
                ).exists()
            ):
                raise CommandError("Token administrativo já utilizado.")
            approval = AdminCodpesApproval.objects.create(
                codpes=codpes,
                approver=approver,
                second_factor_kind=kind,
                second_factor_hash=second_factor_hash,
                payload_hash=payload_hash,
                reason=options.get("reason") or "",
                approved_at=now,
                expires_at=now + timedelta(hours=ttl_hours),
            )
            log_security_event(
                SecurityAccessLog.Event.APPROVAL_CREATED,
                actor=approver,
                codpes=codpes,
                detail=f"aprovação {approval.pk} ({kind})",
                alert=True,
                alert_subject="Aprovação de ADMIN_CODPES criada",
            )

        self.stdout.write(
            self.style.SUCCESS(
                f"Aprovação {approval.pk} criada para codpes {codpes} "
                f"({kind}), válida até {approval.expires_at.isoformat()}."
            )
        )

    def _resolve_approver(self, identifier: str) -> User:
        value = identifier.strip()
        query = User.objects.all()
        approver = None
        if value.isdigit():
            codpes_value = int(value)
            approver = query.filter(codpes=codpes_value).first() or query.filter(
                pk=codpes_value
            ).first()
        if approver is None:
            approver = query.filter(username=value).first()
        if approver is None:
            approver = query.filter(email__iexact=value).first()
        if approver is None:
            raise CommandError("Aprovador não encontrado.")
        if not approver.is_active:
            raise CommandError("Aprovador inativo.")
        if not (
            approver.is_superuser or approver.role == User.Role.ADMINISTRATOR
        ):
            raise CommandError("Aprovador precisa ser Administrador.")
        return approver

    def _factor_hashes(
        self, *, kind: str, token: str, codpes: int, approver: User
    ) -> tuple[str, str]:
        token_hash = hash_token(token)
        payload_hash = hash_token(f"{codpes}:{approver.pk}:{kind}")
        if kind == AdminCodpesApproval.SecondFactorKind.OUT_OF_BAND:
            expected = str(
                getattr(settings, "ADMIN_CODPES_APPROVAL_TOKEN_HASH", "") or ""
            ).strip()
            if not expected:
                raise CommandError(
                    "ADMIN_CODPES_APPROVAL_TOKEN_HASH não configurado."
                )
            if not hmac.compare_digest(token_hash, expected):
                raise CommandError("Token out-of-band inválido.")
            return expected, payload_hash
        if kind == AdminCodpesApproval.SecondFactorKind.ADMIN_SIGNATURE:
            return hash_token(f"signature:{token}:{payload_hash}"), payload_hash
        return token_hash, payload_hash
