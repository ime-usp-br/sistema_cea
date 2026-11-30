"""Reidentificação mediada de titular sob DSAR (RGN-015)."""

from __future__ import annotations

import json

from django.core.management.base import BaseCommand, CommandError
from django.core.serializers.json import DjangoJSONEncoder

from applications.models import ServiceApplication
from applications.privacy import PrivacyError, SubjectAnonymizationService
from users.models import User


class Command(BaseCommand):
    help = (
        "Recupera o payload original cifrado de um titular sob custódia de "
        "chave. Exige ator Administrador, motivo, DSAR e aprovação; grava "
        "PseudonymAccessLog e ApplicationEvent antes de emitir os dados."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--protocol",
            required=True,
            help="Protocolo da inscrição do titular.",
        )
        parser.add_argument(
            "--actor",
            required=True,
            help="ID ou username do Administrador responsável (obrigatório).",
        )
        parser.add_argument(
            "--reason",
            required=True,
            help="Fundamentação da reidentificação.",
        )
        parser.add_argument(
            "--dsar-id",
            dest="dsar_id",
            required=True,
            help="Identificador do pedido DSAR.",
        )
        parser.add_argument(
            "--approval-id",
            dest="approval_id",
            required=True,
            help="Identificador da aprovação do DSAR.",
        )
        parser.add_argument(
            "--confirm",
            action="store_true",
            help="Confirma a leitura do payload reidentificado.",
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
            raise CommandError("A reidentificação é restrita a Administrador.")
        return actor

    def handle(self, *args, **options):
        if not options["confirm"]:
            raise CommandError(
                "Reidentificação mediada: repita com --confirm após validar o DSAR."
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
            payload = SubjectAnonymizationService().reidentify(
                application=application,
                actor=actor,
                reason=options["reason"],
                dsar_id=options["dsar_id"],
                approval_id=options["approval_id"],
            )
        except PrivacyError as exc:
            raise CommandError(str(exc)) from exc
        self.stdout.write(
            json.dumps(payload, cls=DjangoJSONEncoder, ensure_ascii=False, indent=2)
        )
