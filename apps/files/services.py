import contextlib
import hashlib
import logging
import os
import re
import uuid
from collections.abc import Iterator
from typing import Any

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import UploadedFile
from django.utils import timezone

from .models import FileAsset

logger = logging.getLogger(__name__)

TEMP_UPLOAD_PREFIX = "tmp/uploads/"
PSEUDONYM_TEMP_PREFIX = "tmp/pseudonymization/"
PSEUDONYM_FINAL_PREFIX = "pseudonimizado/"
PSEUDONYM_CUSTODY_PREFIX = "custodia-pseudonimizacao/"


def _sanitize_filename(filename: str | None) -> str:
    base = os.path.basename(filename or "arquivo")
    return re.sub(r"[^A-Za-z0-9._-]+", "_", base)[:200]


def create_file_asset(
    *,
    application: Any,
    uploaded_by: Any,
    uploaded_file: UploadedFile,
    purpose: str,
) -> FileAsset:
    """Grava o arquivo no storage privado e registra apenas os metadados."""
    content = uploaded_file.read()
    checksum = hashlib.sha256(content).hexdigest()
    uploaded_file.seek(0)
    filename = _sanitize_filename(uploaded_file.name)
    storage_key = f"{purpose}/{application.pk}/{uuid.uuid4()}-{filename}"
    stored_key = default_storage.save(storage_key, uploaded_file)
    return FileAsset.objects.create(
        original_filename=filename,
        storage_key=stored_key,
        content_type=uploaded_file.content_type or None,
        size_bytes=len(content),
        sha256_checksum=checksum,
        purpose=purpose,
        application=application,
        uploaded_by=uploaded_by,
    )


def create_temporary_file_asset(
    *,
    application: Any,
    uploaded_by: Any,
    uploaded_file: UploadedFile,
    purpose: str,
) -> tuple[FileAsset, str]:
    """Grava o upload em chave temporária e registra o ``FileAsset``.

    A chave temporária permite que a promoção para a chave definitiva ocorra
    apenas depois do commit da transação de negócio. Se a transação falhar, o
    chamador apaga o arquivo temporário; resíduos remanescentes são tratados
    pela tarefa periódica de limpeza.
    """
    content = uploaded_file.read()
    checksum = hashlib.sha256(content).hexdigest()
    uploaded_file.seek(0)
    filename = _sanitize_filename(uploaded_file.name)
    temp_key = (
        f"{TEMP_UPLOAD_PREFIX}{purpose}/{application.pk}/"
        f"{uuid.uuid4()}-{filename}"
    )
    stored_key = default_storage.save(temp_key, uploaded_file)
    asset = FileAsset.objects.create(
        original_filename=filename,
        storage_key=stored_key,
        content_type=uploaded_file.content_type or None,
        size_bytes=len(content),
        sha256_checksum=checksum,
        purpose=purpose,
        application=application,
        uploaded_by=uploaded_by,
    )
    return asset, stored_key


def finalize_file_asset(asset: FileAsset) -> FileAsset:
    """Promove um arquivo de chave temporária para a chave definitiva."""
    temp_key = asset.storage_key
    if not temp_key.startswith(TEMP_UPLOAD_PREFIX):
        return asset
    final_key = (
        f"{asset.purpose}/{asset.application_id}/"
        f"{uuid.uuid4()}-{asset.original_filename}"
    )
    with default_storage.open(temp_key, "rb") as handle:
        stored_key = default_storage.save(final_key, handle)
    FileAsset.objects.filter(pk=asset.pk).update(storage_key=stored_key)
    asset.storage_key = stored_key
    with contextlib.suppress(Exception):
        default_storage.delete(temp_key)
    return asset


def finalize_pending_file_asset(asset_id: Any) -> None:
    """Callback idempotente de ``transaction.on_commit``."""
    asset = FileAsset.objects.filter(pk=asset_id).first()
    if asset is None:
        return
    try:
        finalize_file_asset(asset)
    except Exception:  # noqa: BLE001 - a limpeza periódica reprocessa resíduos
        logger.exception("Falha ao finalizar arquivo temporário %s.", asset_id)


def delete_temp_upload(storage_key: str | None) -> None:
    """Apaga um upload temporário, ignorando ausência ou erro de storage."""
    if not storage_key or not storage_key.startswith(TEMP_UPLOAD_PREFIX):
        return
    with contextlib.suppress(Exception):
        default_storage.delete(storage_key)


def _iter_storage_keys(prefix: str) -> Iterator[str]:
    try:
        directories, files = default_storage.listdir(prefix)
    except (FileNotFoundError, NotImplementedError, OSError):
        return
    for filename in files:
        yield f"{prefix}{filename}"
    for directory in directories:
        yield from _iter_storage_keys(f"{prefix}{directory}/")


def iter_storage_keys(prefix: str) -> Iterator[str]:
    """Expõe a varredura de storage para a limpeza de resíduos de privacidade."""
    yield from _iter_storage_keys(prefix)


def storage_key_exists(storage_key: str | None) -> bool:
    if not storage_key:
        return False
    try:
        return default_storage.exists(storage_key)
    except (NotImplementedError, OSError):
        return False


def storage_key_is_older_than(storage_key: str, min_age_seconds: int) -> bool:
    """True quando a chave já pode ser removida (idade mínima atingida)."""
    if min_age_seconds <= 0:
        return True
    try:
        modified_at = default_storage.get_modified_time(storage_key)
    except (NotImplementedError, AttributeError, OSError):
        return True
    return (timezone.now() - modified_at).total_seconds() >= min_age_seconds


def delete_storage_key(storage_key: str | None) -> bool:
    """Remove uma chave logando (sem silenciar) eventuais falhas de storage."""
    if not storage_key:
        return False
    try:
        if not default_storage.exists(storage_key):
            return False
        default_storage.delete(storage_key)
    except Exception:  # noqa: BLE001 - nova execução da limpeza reprocessa
        logger.exception("Falha ao remover chave de storage %s.", storage_key)
        return False
    return True


def finalize_pending_refund_receipts() -> int:
    """Reprocessa comprovantes que ficaram em chave temporária."""
    finalized = 0
    prefix = f"{TEMP_UPLOAD_PREFIX}{FileAsset.Purpose.PAYMENT_RECEIPT}/"
    for asset in FileAsset.objects.filter(
        purpose=FileAsset.Purpose.PAYMENT_RECEIPT,
        storage_key__startswith=prefix,
    ):
        try:
            finalize_file_asset(asset)
        except Exception:  # noqa: BLE001 - mantém a limpeza disponível
            logger.exception("Falha ao finalizar comprovante temporário %s.", asset.pk)
            continue
        finalized += 1
    return finalized


def delete_orphan_temp_uploads(*, min_age_seconds: int = 3600) -> int:
    """Remove uploads temporários sem ``FileAsset`` associado."""
    prefix = f"{TEMP_UPLOAD_PREFIX}{FileAsset.Purpose.PAYMENT_RECEIPT}/"
    removed = 0
    for storage_key in list(_iter_storage_keys(prefix)):
        if FileAsset.objects.filter(storage_key=storage_key).exists():
            continue
        try:
            modified_at = default_storage.get_modified_time(storage_key)
        except (NotImplementedError, AttributeError, OSError):
            continue
        if (timezone.now() - modified_at).total_seconds() < min_age_seconds:
            continue
        with contextlib.suppress(Exception):
            default_storage.delete(storage_key)
            removed += 1
    return removed


def store_pseudonymization_temp(*, asset_id: Any, content: bytes) -> str:
    """Grava o conteúdo pseudonimizado em chave temporária.

    A promoção para ``pseudonimizado/`` ocorre apenas no ``on_commit`` da
    transação que atualizou o ``FileAsset``; em rollback a chave é removida.
    """
    temp_key = f"{PSEUDONYM_TEMP_PREFIX}{asset_id}/{uuid.uuid4().hex}.bin"
    return default_storage.save(temp_key, ContentFile(content))


def finalize_pseudonymized_asset(
    *, asset_id: Any, temp_key: str, original_key: str | None = None
) -> bool:
    """Promove a chave temporária para a chave definitiva pseudonimizada.

    A remoção da chave temporária e do arquivo original com PII é reprocessável:
    falhas são logadas (nunca silenciadas) e uma nova execução da limpeza volta a
    tentar, usando o ``original_storage_key`` registrado no payload de custódia.
    """
    asset = FileAsset.objects.filter(pk=asset_id).first()
    if asset is None:
        delete_storage_key(temp_key)
        return False
    final_key = f"{PSEUDONYM_FINAL_PREFIX}{asset_id}/{uuid.uuid4().hex}.bin"
    with default_storage.open(temp_key, "rb") as handle:
        stored_key = default_storage.save(final_key, handle)
    FileAsset.objects.filter(pk=asset_id).update(storage_key=stored_key)
    delete_storage_key(temp_key)
    if original_key and not original_key.startswith(PSEUDONYM_FINAL_PREFIX):
        delete_storage_key(original_key)
    return True


def delete_pseudonymization_temp(storage_key: str | None) -> None:
    """Remove uma chave temporária de pseudonimização (rollback/cancelamento)."""
    if not storage_key or not storage_key.startswith(PSEUDONYM_TEMP_PREFIX):
        return
    delete_storage_key(storage_key)


def store_pseudonymized_custody(
    *, subject_hash: str, asset_id: Any, content: bytes
) -> str:
    """Grava o conteúdo original cifrado em custódia de armazenamento."""
    custody_key = (
        f"{PSEUDONYM_CUSTODY_PREFIX}{subject_hash}/"
        f"{asset_id}-{uuid.uuid4().hex}.bin"
    )
    return default_storage.save(custody_key, ContentFile(content))


def read_pseudonymized_custody(storage_key: str) -> bytes:
    """Lê o conteúdo cifrado mantido sob custódia de chave."""
    with default_storage.open(storage_key, "rb") as handle:
        return handle.read()


def delete_pseudonymized_custody(storage_key: str | None) -> None:
    """Remove um conteúdo de custódia (rollback)."""
    if not storage_key or not storage_key.startswith(PSEUDONYM_CUSTODY_PREFIX):
        return
    delete_storage_key(storage_key)


def cleanup_pseudonymization_residues(*, min_age_seconds: int = 3600) -> int:
    """Limpa resíduos de pseudonimização de forma idempotente.

    Chaves temporárias referenciadas por um ``FileAsset`` pendente de commit
    são promovidas; chaves órfãs são removidas. Isso cobre falhas parciais
    entre a gravação do arquivo e o commit da transação.
    """
    cleaned = 0
    for storage_key in list(_iter_storage_keys(PSEUDONYM_TEMP_PREFIX)):
        asset = FileAsset.objects.filter(storage_key=storage_key).first()
        if asset is not None:
            try:
                if finalize_pseudonymized_asset(
                    asset_id=asset.pk, temp_key=storage_key
                ):
                    cleaned += 1
            except Exception:  # noqa: BLE001 - nova execução reprocessa
                logger.exception(
                    "Falha ao finalizar resíduo de pseudonimização %s.", storage_key
                )
            continue
        if not storage_key_is_older_than(storage_key, min_age_seconds):
            continue
        if delete_storage_key(storage_key):
            cleaned += 1
    return cleaned


def create_file_asset_from_bytes(
    *,
    application: Any,
    uploaded_by: Any,
    content: bytes,
    filename: str,
    content_type: str,
    purpose: str,
) -> FileAsset:
    """Grava conteúdo em bytes no storage privado e registra os metadados."""
    checksum = hashlib.sha256(content).hexdigest()
    safe_name = _sanitize_filename(filename)
    storage_key = f"{purpose}/{application.pk}/{uuid.uuid4()}-{safe_name}"
    stored_key = default_storage.save(storage_key, ContentFile(content))
    return FileAsset.objects.create(
        original_filename=safe_name,
        storage_key=stored_key,
        content_type=content_type,
        size_bytes=len(content),
        sha256_checksum=checksum,
        purpose=purpose,
        application=application,
        uploaded_by=uploaded_by,
    )
