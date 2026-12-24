import json
import os
import re
import shutil
import zipfile
from typing import IO

from django.conf import settings
from django.core.serializers.json import DjangoJSONEncoder
from django.db.models import Sum
from django.utils import translation

from apps.accounts.storages import stored_file_storage
from apps.accounts.utils.language import resolve_recipient_language
from apps.privacy.exports.user_data import DOCUMENTS, file_entry, stored_files

BYTES_PER_MB = 1024 * 1024
FILES_FOLDER = 'files'
MAX_NAME_LENGTH = 150
UNSAFE_CHARACTERS = re.compile(r'[\x00-\x1f\x7f/\\:*?"<>|]+')


class ExportTooLargeError(Exception):
    pass


def safe_name(name: str) -> str:
    """A file name that cannot leave the folder where the archive is extracted."""
    cleaned = UNSAFE_CHARACTERS.sub('_', name).strip(' .')
    stem, extension = os.path.splitext(cleaned)
    extension = extension[:20]
    return f'{stem[: MAX_NAME_LENGTH - len(extension)]}{extension}' or 'file'


def unique_name(name: str, used: set[str]) -> str:
    stem, extension = os.path.splitext(name)
    candidate, number = name, 1
    while candidate.lower() in used:
        number += 1
        candidate = f'{stem} ({number}){extension}'
    used.add(candidate.lower())
    return candidate


def _write_json(archive: zipfile.ZipFile, name: str, content) -> None:
    archive.writestr(
        name,
        json.dumps(content, cls=DjangoJSONEncoder, ensure_ascii=False, indent=2),
    )


def _write_file(archive: zipfile.ZipFile, name: str, stored_name: str) -> bool:
    try:
        source = stored_file_storage().open(stored_name, 'rb')
    except FileNotFoundError:
        return False
    info = zipfile.ZipInfo(name)
    info.compress_type = zipfile.ZIP_DEFLATED
    with source, archive.open(info, 'w', force_zip64=True) as target:
        shutil.copyfileobj(source, target)
    return True


def _write_files(archive: zipfile.ZipFile, user) -> None:
    manifest = []
    used: set[str] = set()
    for stored_file in stored_files(user).iterator():
        entry = file_entry(stored_file)
        name = unique_name(safe_name(stored_file.download_name), used)
        path = f'{FILES_FOLDER}/{name}'
        if _write_file(archive, path, stored_file.file.name):
            entry['path'] = path
        else:
            entry['missing'] = True
        manifest.append(entry)
    _write_json(archive, 'files.json', manifest)


def write_user_archive(user, output: IO[bytes]) -> None:
    total = stored_files(user).aggregate(value=Sum('size'))['value'] or 0
    if total > settings.DATA_EXPORT_MAX_MB * BYTES_PER_MB:
        raise ExportTooLargeError()
    with (
        translation.override(resolve_recipient_language(user)),
        zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as archive,
    ):
        for name, content in DOCUMENTS.items():
            _write_json(archive, name, content(user))
        _write_files(archive, user)
