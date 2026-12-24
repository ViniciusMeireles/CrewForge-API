"""
Completed deletions, kept in the storage apart from the database so that a restored
backup can repeat them (ADR-018). Entries hold ids and dates only.
"""

import json
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime

from django.core.files.base import ContentFile

from apps.accounts.storages import stored_file_storage

LEDGER_PREFIX = 'private/deletion-ledger/'


@dataclass(frozen=True)
class LedgerEntry:
    kind: str
    subject_id: int
    requested_at: datetime
    completed_at: datetime

    @property
    def name(self) -> str:
        return f'{LEDGER_PREFIX}{self.kind}-{self.subject_id}.json'


def write_entry(entry: LedgerEntry) -> None:
    storage = stored_file_storage()
    if storage.exists(entry.name):
        storage.delete(entry.name)
    storage.save(
        entry.name,
        ContentFile(
            json.dumps(
                {
                    'kind': entry.kind,
                    'subject_id': entry.subject_id,
                    'requested_at': entry.requested_at.isoformat(),
                    'completed_at': entry.completed_at.isoformat(),
                }
            ).encode()
        ),
    )


def read_entries() -> Iterator[LedgerEntry]:
    storage = stored_file_storage()
    try:
        _folders, names = storage.listdir(LEDGER_PREFIX)
    except FileNotFoundError:
        return
    for name in sorted(names):
        if not name.endswith('.json'):
            continue
        with storage.open(f'{LEDGER_PREFIX}{name}', 'rb') as source:
            data = json.loads(source.read())
        yield LedgerEntry(
            kind=data['kind'],
            subject_id=data['subject_id'],
            requested_at=datetime.fromisoformat(data['requested_at']),
            completed_at=datetime.fromisoformat(data['completed_at']),
        )
