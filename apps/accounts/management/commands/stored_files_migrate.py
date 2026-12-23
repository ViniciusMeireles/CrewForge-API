import hashlib
from dataclasses import dataclass, field

from django.core.files.base import ContentFile
from django.core.files.storage import storages
from django.core.management import BaseCommand, CommandError

from apps.accounts.models.files import StoredFile
from apps.accounts.services.stored_files import area_for, name_in_area, strip_area
from apps.accounts.storages import is_public_name, stored_file_storage

ORPHAN_ROOTS = ('stored', 'public', 'private')
CHUNK_SIZE = 1024 * 1024


@dataclass
class Report:
    copied: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    renamed: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    orphans: list[str] = field(default_factory=list)


def fingerprint(storage, name: str) -> tuple[int, str]:
    digest = hashlib.sha256()
    size = 0
    with storage.open(name, 'rb') as content:
        while chunk := content.read(CHUNK_SIZE):
            digest.update(chunk)
            size += len(chunk)
    return size, digest.hexdigest()


def walk(storage, root: str):
    try:
        directories, files = storage.listdir(root)
    except FileNotFoundError, NotADirectoryError:
        return
    for name in files:
        yield f'{root}/{name}'
    for directory in directories:
        yield from walk(storage, f'{root}/{directory}')


class Command(BaseCommand):
    help = (
        'Copy StoredFile content between local disk (MEDIA_ROOT) and object storage, '
        'verify size and SHA-256, and report missing and orphaned files. Never deletes '
        'from the source.'
    )

    def add_arguments(self, parser):
        parser.add_argument('--to', choices=['object', 'disk'], required=True)
        parser.add_argument('--dry-run', action='store_true')

    def handle(self, *args, **options):
        self.to_object = options['to'] == 'object'
        self.dry_run = options['dry_run']
        self.disk = storages['default']
        self.objects = stored_file_storage()
        report = Report()
        known: set[str] = set()

        queryset = StoredFile.objects.filter(is_active=True).exclude(file='')
        for stored_file in queryset.order_by('id').iterator():
            name = stored_file.file.name
            target_name = name_in_area(name, area_for(stored_file.viewing_permission))
            known.update({name, target_name, strip_area(name)})
            self.migrate(stored_file, name, target_name, report)

        for name in StoredFile.objects.exclude(file='').values_list('file', flat=True):
            known.update({name, strip_area(name)})
        source = self.disk if self.to_object else None
        report.orphans = self.orphans(source, known)
        self.write_report(report)
        if report.failed:
            raise CommandError(f'{len(report.failed)} file(s) failed verification.')

    def bucket(self, name: str):
        return (
            self.objects.public_storage
            if is_public_name(name)
            else self.objects.private_storage
        )

    def source_and_target(self, name: str, target_name: str):
        if self.to_object:
            return self.disk, self.bucket(target_name)
        return self.bucket(name), self.disk

    def migrate(self, stored_file, name, target_name, report: Report) -> None:
        source, target = self.source_and_target(name, target_name)
        source_name = next(
            (
                candidate
                for candidate in (name, strip_area(name))
                if source.exists(candidate)
            ),
            None,
        )
        if source_name is None:
            report.missing.append(f'{stored_file.uuid} {name}')
            return
        expected = fingerprint(source, source_name)
        if target.exists(target_name) and fingerprint(target, target_name) == expected:
            report.skipped.append(target_name)
        elif self.dry_run:
            report.copied.append(target_name)
            return
        else:
            if target.exists(target_name):
                target.delete(target_name)
            with source.open(source_name, 'rb') as content:
                saved = target.save(target_name, ContentFile(content.read()))
            if saved != target_name or fingerprint(target, target_name) != expected:
                report.failed.append(f'{stored_file.uuid} {target_name}')
                return
            report.copied.append(target_name)
        if name != target_name and not self.dry_run:
            StoredFile.objects.filter(pk=stored_file.pk).update(file=target_name)
            report.renamed.append(f'{name} -> {target_name}')

    def orphans(self, source, known: set[str]) -> list[str]:
        if source is not None:
            return sorted(
                name
                for root in ORPHAN_ROOTS
                for name in walk(source, root)
                if name not in known
            )
        found: list[str] = []
        for bucket, roots in (
            (self.objects.public_storage, ('public',)),
            (self.objects.private_storage, ('private', 'stored')),
        ):
            found.extend(
                name
                for root in roots
                for name in walk(bucket, root)
                if name not in known
            )
        return sorted(found)

    def write_report(self, report: Report) -> None:
        prefix = '[dry run] ' if self.dry_run else ''
        self.stdout.write(
            f'{prefix}copied={len(report.copied)} skipped={len(report.skipped)} '
            f'renamed={len(report.renamed)} missing={len(report.missing)} '
            f'orphans={len(report.orphans)} failed={len(report.failed)}'
        )
        for label, items in (
            ('missing source', report.missing),
            ('orphan (not copied)', report.orphans),
            ('failed verification', report.failed),
        ):
            for item in items:
                self.stdout.write(f'{label}: {item}')
