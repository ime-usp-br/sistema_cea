"""Journal de intenção de storage da importação legada.

O journal garante que a gravação de arquivos acompanhe a atomicidade da
inscrição. Antes de tocar o storage, a importação registra a intenção
(``storage_key``, ``sha256``, protocolo) com estado ``pending``. Quando a
transação de banco confirma, ``mark_committed`` promove o estado para
``committed``. Se a transação falha ou o processo é interrompido, a limpeza
idempotente remove arquivos cujo ``storage_key`` não possui ``FileAsset``
correspondente, sem apagar arquivos referenciados.
"""

from __future__ import annotations

import contextlib
import json
import logging
from typing import Any

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage

from files.models import FileAsset

logger = logging.getLogger(__name__)

JOURNAL_KEY = "legacy_import/storage_journal.json"
PENDING = "pending"
COMMITTED = "committed"


def _read_entries() -> list[dict[str, Any]]:
    try:
        with default_storage.open(JOURNAL_KEY, "rb") as handle:
            payload = json.loads(handle.read().decode("utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError, TypeError):
        logger.exception("Journal de storage ilegível; iniciando vazio.")
        return []
    if not isinstance(payload, list):
        return []
    return [
        entry
        for entry in payload
        if isinstance(entry, dict) and entry.get("storage_key")
    ]


def _write_entries(entries: list[dict[str, Any]]) -> None:
    payload = json.dumps(entries, ensure_ascii=False, sort_keys=True).encode("utf-8")
    with contextlib.suppress(Exception):
        if default_storage.exists(JOURNAL_KEY):
            default_storage.delete(JOURNAL_KEY)
    default_storage.save(JOURNAL_KEY, ContentFile(payload))


def list_entries() -> list[dict[str, Any]]:
    """Retorna uma cópia das entradas atuais do journal."""
    return [dict(entry) for entry in _read_entries()]


def register_pending(*, storage_key: str, sha256: str, protocol: str) -> None:
    """Registra a intenção antes da gravação física do arquivo."""
    entries = [
        entry for entry in _read_entries() if entry.get("storage_key") != storage_key
    ]
    entries.append(
        {
            "storage_key": storage_key,
            "sha256": sha256,
            "protocol": protocol,
            "state": PENDING,
        }
    )
    _write_entries(entries)


def mark_committed(storage_key: str) -> None:
    """Marca como confirmado após o commit da transação de negócio."""
    entries = _read_entries()
    changed = False
    for entry in entries:
        if entry.get("storage_key") == storage_key:
            entry["state"] = COMMITTED
            changed = True
    if changed:
        _write_entries(entries)


def discard(storage_key: str) -> None:
    """Remove a intenção/pendência de um arquivo que não será mantido."""
    entries = [entry for entry in _read_entries() if entry.get("storage_key") != storage_key]
    _write_entries(entries)


def _remove_orphan(entries: list[dict[str, Any]], entry: dict[str, Any]) -> bool:
    storage_key = str(entry["storage_key"])
    if FileAsset.objects.filter(storage_key=storage_key).exists():
        return False
    try:
        if default_storage.exists(storage_key):
            default_storage.delete(storage_key)
    except Exception:  # noqa: BLE001 - mantém a entrada para nova tentativa
        logger.exception("Falha ao remover arquivo órfão %s.", storage_key)
        return False
    entries.remove(entry)
    return True


def cleanup_protocol(protocol: str) -> int:
    """Remove órfãos de um protocolo após rollback da inscrição."""
    entries = _read_entries()
    removed = 0
    for entry in list(entries):
        if str(entry.get("protocol") or "") != str(protocol or ""):
            continue
        if _remove_orphan(entries, entry):
            removed += 1
    if removed:
        _write_entries(entries)
    return removed


def cleanup_orphans() -> int:
    """Remove, de forma idempotente, arquivos sem ``FileAsset`` associado.

    Executado no início de cada importação (inclusive ``--update``) para
    tratar resíduos de processos interrompidos. Entradas cujo ``FileAsset``
    existe são preservadas.
    """
    entries = _read_entries()
    removed = 0
    for entry in list(entries):
        if _remove_orphan(entries, entry):
            removed += 1
    if removed:
        _write_entries(entries)
    return removed
