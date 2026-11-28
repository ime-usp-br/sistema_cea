from __future__ import annotations

from django.contrib.auth.models import Group, Permission
from django.contrib.contenttypes.models import ContentType
from django.db.models.base import Model as DjangoModel

from notifications.models import NotificationTemplate
from terms.models import AcademicTerm

from .models import User

# Grupo restrito de admin mantido apenas para compatibilidade histórica. A
# Secretaria NÃO pertence mais a ele nem tem ``is_staff`` (RN-002/RN-013):
# a operação de semestres e templates acontece nas telas próprias do sistema.
SECRETARIAT_ADMIN_GROUP = "Secretaria (admin restrito)"

SECRETARIAT_MODEL_ACTIONS: dict[type[DjangoModel], tuple[str, ...]] = {
    AcademicTerm: ("view", "add", "change"),
    NotificationTemplate: ("view", "change"),
}


def ensure_secretariat_admin_permissions() -> dict[str, list[str]]:
    """Sincroniza (idempotente) o acesso administrativo do sistema.

    Política vigente (RN-002/RN-013):

    - somente Administradores têm ``is_staff=True``;
    - a Secretaria tem ``is_staff=False`` e é removida do grupo restrito;
    - o grupo restrito continua existindo (vazio de Secretaria) para permitir
      concessões pontuais futuras via administrador.

    Retorna um resumo para diagnóstico.
    """
    group, _ = Group.objects.get_or_create(name=SECRETARIAT_ADMIN_GROUP)

    permissions: list[Permission] = []
    applied: list[str] = []
    for model, actions in SECRETARIAT_MODEL_ACTIONS.items():
        content_type = ContentType.objects.get_for_model(model)
        for action in actions:
            codename = f"{action}_{model._meta.model_name}"
            perm = Permission.objects.filter(
                content_type=content_type, codename=codename
            ).first()
            if perm is None:
                continue
            permissions.append(perm)
            applied.append(codename)
    group.permissions.set(permissions)

    User.objects.filter(role=User.Role.ADMINISTRATOR).update(is_staff=True)
    User.objects.filter(role=User.Role.SECRETARIAT).update(is_staff=False)

    for user in User.objects.filter(role=User.Role.SECRETARIAT):
        user.groups.remove(group)

    return {"codenames": applied}
