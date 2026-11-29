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
