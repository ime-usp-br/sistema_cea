"""Mixins compartilhados de blindagem do Django Admin (P0-2/RN-002).

O admin é uma ferramenta de inspeção e suporte. Registros de negócio,
financeiros e de trilha não podem ser criados nem excluídos pelo admin, e
campos de estado/valor são somente leitura. A exclusão física é proibida pela
política de retenção total (`soft_deleted_at`).
"""

from __future__ import annotations

from typing import Any


class NoDeleteAdminMixin:
    """Impede exclusão (individual e via ``delete_selected``)."""

    def has_delete_permission(self, request, obj: Any = None) -> bool:
        return False

    def get_actions(self, request):
        actions = super().get_actions(request)  # type: ignore[misc]
        actions.pop("delete_selected", None)
        return actions


class ImmutableBusinessAdmin(NoDeleteAdminMixin):
    """Sem criação, sem exclusão: apenas leitura/edição controlada."""

    def has_add_permission(self, request) -> bool:
        return False
