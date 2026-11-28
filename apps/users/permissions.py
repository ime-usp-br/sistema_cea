"""Guarda centralizada de conflito de interesse (RN-004).

Nenhum ator pode decidir sobre uma inscrição da qual é titular, nem revisar uma
submissão de auditoria que ele próprio enviou, nem operar sobre o próprio
usuário em fluxos de decisão. A regra vale para Secretaria, Administradores e
Docentes, sem exceção por ``is_superuser``.
"""

from __future__ import annotations

from typing import Any

from django.core.exceptions import PermissionDenied

from .models import User


def has_conflict_of_interest(
    actor: User,
    application: Any = None,
    submission: Any = None,
    target_user: User | None = None,
) -> bool:
    """Indica se ``actor`` tem conflito com o alvo informado."""
    if target_user is not None and target_user.pk == actor.pk:
        return True
    if application is not None and getattr(application, "owner_id", None) == actor.pk:
        return True
    if submission is not None:
        if getattr(submission, "submitted_by_id", None) == actor.pk:
            return True
        submission_application = getattr(submission, "application", None)
        if (
            submission_application is not None
            and getattr(submission_application, "owner_id", None) == actor.pk
        ):
            return True
    return False


def assert_no_conflict_of_interest(
    actor: User,
    application: Any = None,
    submission: Any = None,
    target_user: User | None = None,
) -> None:
    """Levanta ``PermissionDenied`` quando há conflito de interesse."""
    if has_conflict_of_interest(
        actor, application=application, submission=submission, target_user=target_user
    ):
        raise PermissionDenied(
            "Conflito de interesse: você não pode decidir sobre este registro."
        )
