import logging
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from django.db import transaction

from apps.accounts.choices import StoredFileAccess
from apps.accounts.consts import STORED_FILE_PRIVATE_PREFIX, STORED_FILE_PUBLIC_PREFIX
from apps.accounts.storages import stored_file_storage
from apps.accounts.utils.files import is_inline_content_type

if TYPE_CHECKING:
    from apps.accounts.models.files import StoredFile

logger = logging.getLogger(__name__)

AREA_PREFIXES = (STORED_FILE_PUBLIC_PREFIX, STORED_FILE_PRIVATE_PREFIX)


def area_for(viewing_permission: str | None) -> str:
    if viewing_permission == StoredFileAccess.PUBLIC:
        return STORED_FILE_PUBLIC_PREFIX
    return STORED_FILE_PRIVATE_PREFIX


def strip_area(name: str) -> str:
    for prefix in AREA_PREFIXES:
        if name.startswith(prefix):
            return name[len(prefix) :]
    return name


def name_in_area(name: str, area: str) -> str:
    return f'{area}{strip_area(name)}'


def delete_object(name: str | None) -> None:
    """Like ``remove_object``, but a storage error reaches the caller."""
    if name:
        stored_file_storage().delete(name)


def remove_object(name: str, *, uuid: Any = None) -> None:
    try:
        stored_file_storage().delete(name)
    except Exception:
        logger.exception(
            'stored_file.object_remove_failed', extra={'uuid': str(uuid), 'key': name}
        )


def remove_object_on_commit(name: str | None, *, uuid: Any = None) -> None:
    if not name:
        return
    transaction.on_commit(lambda: remove_object(name, uuid=uuid))


def move_to_area(stored_file: StoredFile, area: str) -> None:
    old_name = stored_file.file.name
    new_name = name_in_area(old_name, area)
    try:
        new_name = stored_file_storage().copy(old_name, new_name)
    except Exception:
        logger.exception(
            'stored_file.object_move_failed',
            extra={'uuid': str(stored_file.uuid), 'key': old_name},
        )
        raise
    stored_file.file.name = new_name
    remove_object_on_commit(old_name, uuid=stored_file.uuid)


def content_disposition(stored_file: StoredFile, *, download: bool) -> str:
    kind = (
        'inline'
        if is_inline_content_type(stored_file.content_type) and not download
        else 'attachment'
    )
    return f"{kind}; filename*=UTF-8''{quote(stored_file.download_name)}"


def download_redirect_url(stored_file: StoredFile, *, download: bool) -> str:
    storage = stored_file_storage()
    name = stored_file.file.name
    disposition = content_disposition(stored_file, download=download)
    if name.startswith(STORED_FILE_PUBLIC_PREFIX) and disposition.startswith('inline'):
        return storage.public_url(name)
    return storage.signed_url(
        name,
        content_type=stored_file.content_type or 'application/octet-stream',
        disposition=disposition,
    )
