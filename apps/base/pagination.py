"""Paginação de servidor reutilizável para as listagens operacionais (RN-036)."""

from __future__ import annotations

from typing import Any

from django.core.paginator import Page, Paginator

PAGE_SIZE_CHOICES = (25, 50)
DEFAULT_PAGE_SIZE = 25


def resolve_page_size(request: Any) -> int:
    raw = request.GET.get("page_size")
    try:
        size = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_PAGE_SIZE
    return size if size in PAGE_SIZE_CHOICES else DEFAULT_PAGE_SIZE


def paginate(request: Any, object_list: Any) -> tuple[Page, int]:
    """Pagina ``object_list`` lendo ``page`` e ``page_size`` da requisição."""
    page_size = resolve_page_size(request)
    paginator = Paginator(object_list, page_size)
    return paginator.get_page(request.GET.get("page")), page_size
