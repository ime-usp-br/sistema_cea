"""Anonimização irreversível de PII de um titular (RN-040/DSAR)."""

from __future__ import annotations

from django.core.management.base import BaseCommand, CommandError

from applications.models import ServiceApplication
from applications.privacy import PrivacyError, SubjectAnonymizationService
from users.models import User


class Command(BaseCommand):
    help = (
        "Anonimiza irreversivelmente os dados pessoais do titular de uma "
        "inscrição encerrada e sem pendência financeira, preservando protocolo, "
        "valores contábeis e trilha financeira (RN-040)."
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
            help="Fundamentação jurídica/institucional da anonimização.",
        )
        parser.add_argument(
            "--actor",
            help="ID ou username do Administrador responsável (opcional em CLI).",
        )
        parser.add_argument(
            "--confirm",
            action="store_true",
            help="Confirma a operação irreversível.",
        )

    def handle(self, *args, **options):
        if not options["confirm"]:
            raise CommandError(
                "Operação irreversível: repita com --confirm após validar a base legal."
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
        actor = None
        if options.get("actor"):
            actor = (
                User.objects.filter(pk=options["actor"]).first()
                if str(options["actor"]).isdigit()
                else User.objects.filter(username=options["actor"]).first()
            )
            if actor is None:
                raise CommandError("Administrador informado em --actor não encontrado.")
        try:
            result = SubjectAnonymizationService().anonymize(
                application=application,
                actor=actor,
                reason=options["reason"],
                confirm=True,
            )
        except PrivacyError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(
            self.style.SUCCESS(
                "Anonimização concluída: "
                f"{result['applications']} inscrição(ões), "
                f"{result['files_removed']} arquivo(s) pessoal(is), "
                f"usuário anonimizado={result['user_anonymized']}."
            )
        )
