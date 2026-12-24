from pathlib import Path

from django.conf import settings
from django.core.checks import Error, register

from apps.privacy.registry import (
    LegalDocumentError,
    compute_checksums,
    load_documents,
    read_checksums,
)


@register('legal_documents')
def check_legal_documents(app_configs, **kwargs) -> list:
    root = Path(settings.LEGAL_DOCUMENTS_DIR)
    try:
        documents = load_documents(str(root))
        actual = compute_checksums(root, documents)
        recorded = read_checksums(root)
    except LegalDocumentError as exc:
        return [Error(str(exc), id='privacy.E001')]
    errors = [
        Error(
            f'{key} has no checksum.',
            hint='Run "manage.py legal_checksums" before publishing it.',
            id='privacy.E002',
        )
        for key in actual
        if key not in recorded
    ]
    errors += [
        Error(
            f'{key} changed or was removed after it was published.',
            hint='Restore it and publish a new version instead.',
            id='privacy.E003',
        )
        for key, digest in recorded.items()
        if actual.get(key) != digest
    ]
    return errors
