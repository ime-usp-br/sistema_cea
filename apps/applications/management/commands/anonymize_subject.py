"""Pseudonimização reversível de PII de um titular (RN-040/RGN-015)."""

from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError

from applications.models import ServiceApplication
from applications.privacy import PrivacyError, SubjectAnonymizationService
from users.models import User


class Command(BaseCommand):
    help = (
        "Pseudonimiza a PII do titular de uma inscrição encerrada e sem "
        "pendência financeira, preservando protocolo, valores contábeis e "
        "trilha financeira. O payload original fica cifrado sob custódia de "
        "chave em SubjectPseudonym (RN-040/RGN-015)."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--protocol",
            required=True,
            help="Protocolo da inscrição do titular.",
        )
        parser.add_argument(
            "--reason",
            required=True,
            help="Fundamentação jurídica/institucional da pseudonimização.",
        )
        parser.add_argument(
            "--actor",
            required=True,
            help="ID ou username do Administrador responsável (obrigatório).",
        )
        parser.add_argument(
            "--confirm",
            action="store_true",
            help="Confirma a operação de pseudonimização.",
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
            raise CommandError(
                "A pseudonimização é restrita a um Administrador válido."
            )
        return actor

    def handle(self, *args, **options):
        if not options["confirm"]:
            raise CommandError(
                "Operação sob custódia de chave: repita com --confirm após "
                "validar a base legal."
            )
        application = (
            ServiceApplication.all_objects.filter(protocol=options["protocol"])
            .select_related("owner")
            .first()
        )
        if application is None:
            raise CommandError(
                f"Inscrição com protocolo {options['protocol']} não encontrada."
            )
        actor = self._resolve_actor(options["actor"])
        try:
            result = SubjectAnonymizationService().pseudonymize(
                application=application,
                actor=actor,
                reason=options["reason"],
                confirm=True,
            )
        except PrivacyError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(
            self.style.SUCCESS(
                "Pseudonimização concluída: "
                f"{result['applications']} inscrição(ões), "
                f"{result['files_pseudonymized']} arquivo(s) pseudonimizado(s), "
                f"chave v{result['key_version']}, "
                f"usuário pseudonimizado={result['user_pseudonymized']}."
            )
        )
