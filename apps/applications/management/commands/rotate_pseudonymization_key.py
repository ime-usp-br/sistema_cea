"""Rotação da chave de pseudonimização (RGN-015/RRS-005)."""

from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError

from applications.privacy import PrivacyError, SubjectAnonymizationService
from users.models import User


class Command(BaseCommand):
    help = (
        "Re-cifra todos os payloads de SubjectPseudonym com a versão de chave "
        "informada (ou com PSEUDONYMIZATION_ACTIVE_VERSION). A chave nunca é "
        "gravada no banco; apenas a versão usada é persistida."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--actor",
            required=True,
            help="ID ou username do Administrador responsável (obrigatório).",
        )
        parser.add_argument(
            "--reason",
            required=True,
            help="Fundamentação da rotação de chave.",
        )
        parser.add_argument(
            "--to-version",
            dest="to_version",
            help="Versão de destino (padrão: PSEUDONYMIZATION_ACTIVE_VERSION).",
        )
        parser.add_argument(
            "--confirm",
            action="store_true",
            help="Confirma a rotação de chave.",
        )

    def _resolve_actor(self, value: str) -> User:
        query = (
            User.objects.filter(pk=value)
            if str(value).isdigit()
            else User.objects.filter(username=value)
        )
        actor = query.first()
        if actor is None:
            raise CommandError("Administrador informado em --actor não encontrado.")
        if not actor.is_active:
            raise CommandError("O Administrador informado em --actor está inativo.")
        if not (actor.is_superuser or actor.role == User.Role.ADMINISTRATOR):
            raise CommandError("A rotação de chave é restrita a Administrador.")
        return actor

    def handle(self, *args, **options):
        if not options["confirm"]:
            raise CommandError(
                "Rotação de chave: repita com --confirm após validar a custódia."
            )
        actor = self._resolve_actor(options["actor"])
        try:
            rotated = SubjectAnonymizationService().rotate_keys(
                actor=actor,
                reason=options["reason"],
                to_version=options.get("to_version"),
                confirm=True,
            )
        except PrivacyError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(
            self.style.SUCCESS(
                f"Rotação de chave concluída: {rotated} payload(s) re-cifrado(s)."
            )
        )
