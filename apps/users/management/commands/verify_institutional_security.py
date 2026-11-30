"""Valida a postura de segurança institucional no boot (RGN-011).

Falha o boot quando:
- algum ``codpes`` de ``ADMIN_CODPES`` não possui aprovação ativa com
  aprovador distinto e segundo fator verificável;
- DEV/HOMOLOG público contém usuário fora da allowlist sintética.
"""

from __future__ import annotations

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from users.models import SecurityAccessLog, User
from users.security import get_active_admin_approval, log_security_event


class Command(BaseCommand):
    help = "Verifica aprovações de ADMIN_CODPES e a allowlist sintética."

    def add_arguments(self, parser):
        parser.add_argument(
            "--no-synthetic-check",
            action="store_true",
            help="Ignora a verificação de dados sintéticos em DEV/HOMOLOG.",
        )

    def handle(self, *args, **options):
        errors = self._approval_errors()
        public_env = settings.APP_ENV in {"dev", "homolog"} and not getattr(
            settings, "ALLOW_REAL_DATA_IN_PUBLIC_ENV", False
        )
        if public_env and not options["no_synthetic_check"]:
            errors.extend(self._synthetic_errors())
        if errors:
            raise CommandError(" ".join(errors))
        log_security_event(
            SecurityAccessLog.Event.BOOT_VERIFIED,
            detail=(
                "boot verificado; env público sem dados reais"
                if public_env
                else "boot verificado"
            ),
        )
        self.stdout.write(
            self.style.SUCCESS("Postura de segurança institucional verificada.")
        )

    def _approval_errors(self) -> list[str]:
        errors: list[str] = []
        for codpes in sorted(settings.ADMIN_CODPES):
            if get_active_admin_approval(codpes) is None:
                errors.append(
                    f"ADMIN_CODPES {codpes} não possui AdminCodpesApproval "
                    "ativa com aprovador distinto e segundo fator verificável."
                )
        return errors

    def _synthetic_errors(self) -> list[str]:
        allowed_domains = set(getattr(settings, "SYNTHETIC_USER_EMAIL_ALLOWLIST", set()))
        allowed_codpes = set(getattr(settings, "SYNTHETIC_USER_CODPES", set()))
        errors: list[str] = []
        # Itera todos os usuários (inclusive com email vazio/nulo): registros
        # sem e-mail não podem escapar da allowlist sintética (FIS-001).
        for codpes, email in (
            User.objects.order_by("pk")
            .values_list("codpes", "email")
            .iterator()
        ):
            if codpes is not None and codpes in allowed_codpes:
                continue
            domain = (email or "").strip().rsplit("@", 1)[-1].strip().lower()
            if domain and domain in allowed_domains:
                continue
            errors.append(
                f"Usuário fora da allowlist sintética em {settings.APP_ENV}: "
                f"codpes={codpes or '-'} domínio={domain or '-'}."
            )
            if len(errors) >= 10:
                errors.append("Mais usuários não sintéticos omitidos.")
                break
        return errors
