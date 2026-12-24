from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand

from apps.privacy.registry import (
    CHECKSUMS_FILE,
    compute_checksums,
    load_documents,
    read_checksums,
)


class Command(BaseCommand):
    help = 'Record the checksum of new Legal Document versions; never replace one.'
    requires_system_checks = []

    def handle(self, *args, **options):
        root = Path(settings.LEGAL_DOCUMENTS_DIR)
        recorded = read_checksums(root)
        actual = compute_checksums(root, load_documents(str(root)))
        added = {key: value for key, value in actual.items() if key not in recorded}
        lines = [f'{digest}  {key}\n' for key, digest in {**recorded, **added}.items()]
        (root / CHECKSUMS_FILE).write_text(''.join(lines), encoding='utf-8')
        for key in added:
            self.stdout.write(f'Added {key}')
        self.stdout.write(f'{len(added)} new version(s).')
