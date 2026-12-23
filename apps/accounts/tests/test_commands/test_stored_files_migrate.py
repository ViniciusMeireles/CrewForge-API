from io import StringIO

from django.core.files.base import ContentFile
from django.core.files.storage import storages
from django.core.management import CommandError, call_command
from django.test import TestCase

from apps.accounts.factories.files import StoredFileFactory
from apps.accounts.models.files import StoredFile
from apps.accounts.tests.test_stored_files.object_storage import object_storage


class StoredFilesMigrateTestCase(TestCase):
    def setUp(self):
        self.disk = storages['default']
        self.private_file = StoredFileFactory.create()
        self.public_file = StoredFileFactory.create(public=True)
        self.legacy_file = StoredFileFactory.create()
        legacy_name = self.legacy_file.file.name.removeprefix('private/')
        self.disk.delete(self.legacy_file.file.name)
        self.disk.save(legacy_name, ContentFile(b'legacy'))
        StoredFile.objects.filter(pk=self.legacy_file.pk).update(file=legacy_name)

    def run_command(self, *args):
        out = StringIO()
        call_command('stored_files_migrate', *args, stdout=out)
        return out.getvalue()

    def names(self):
        return {
            stored_file.pk: stored_file.file.name
            for stored_file in StoredFile.objects.filter(
                pk__in=[self.private_file.pk, self.public_file.pk, self.legacy_file.pk]
            )
        }

    def test_copies_and_verifies(self):
        with object_storage() as buckets:
            output = self.run_command('--to=object')
            names = self.names()
            self.assertTrue(buckets.private.exists(names[self.private_file.pk]))
            self.assertTrue(buckets.public.exists(names[self.public_file.pk]))
            legacy = names[self.legacy_file.pk]
            self.assertTrue(legacy.startswith('private/stored/files/'))
            with buckets.private.open(legacy) as content:
                self.assertEqual(content.read(), b'legacy')
        self.assertIn('copied=3', output)
        self.assertIn('renamed=1', output)
        self.assertIn('failed=0', output)

    def test_source_untouched(self):
        before = {name: self.disk.size(name) for name in self.names().values()}
        with object_storage():
            self.run_command('--to=object')
        for name, size in before.items():
            self.assertTrue(self.disk.exists(name))
            self.assertEqual(self.disk.size(name), size)

    def test_second_run_skips(self):
        with object_storage():
            self.run_command('--to=object')
            output = self.run_command('--to=object')
        self.assertIn('copied=0 skipped=3', output)

    def test_dry_run_writes_nothing(self):
        before = self.names()
        with object_storage() as buckets:
            output = self.run_command('--to=object', '--dry-run')
            for name in before.values():
                self.assertFalse(buckets.private.exists(name))
                self.assertFalse(buckets.public.exists(name))
        self.assertEqual(self.names(), before)
        self.assertIn('[dry run] copied=3', output)

    def test_reports_missing_and_orphans(self):
        missing = StoredFileFactory.create()
        self.disk.delete(missing.file.name)
        self.disk.save('private/stored/files/orphan.txt', ContentFile(b'orphan'))
        with object_storage() as buckets:
            output = self.run_command('--to=object')
            self.assertFalse(buckets.private.exists('private/stored/files/orphan.txt'))
        self.assertIn(f'missing source: {missing.uuid}', output)
        self.assertIn('orphan (not copied): private/stored/files/orphan.txt', output)

    def test_inactive_files_are_not_copied(self):
        inactive = StoredFileFactory.create(is_active=False)
        with object_storage() as buckets:
            self.run_command('--to=object')
            self.assertFalse(buckets.private.exists(inactive.file.name))

    def test_verification_failure_exits_1(self):
        with object_storage() as buckets:
            original_save = buckets.private.save

            def corrupt(name, content, max_length=None):
                return original_save(name, ContentFile(b'corrupted'), max_length)

            buckets.private.save = corrupt
            with self.assertRaisesMessage(CommandError, 'failed verification'):
                self.run_command('--to=object')

    def test_round_trip_to_disk(self):
        with object_storage() as buckets:
            self.run_command('--to=object')
            created = StoredFileFactory.create()
            self.assertTrue(buckets.private.exists(created.file.name))
            self.assertFalse(self.disk.exists(created.file.name))
            output = self.run_command('--to=disk')
        self.assertTrue(self.disk.exists(created.file.name))
        with self.disk.open(created.file.name) as content:
            self.assertEqual(content.read(), b'Hello, World!')
        self.assertIn('failed=0', output)

    def test_legacy_source_is_not_an_orphan_after_rename(self):
        legacy_name = self.legacy_file.file.name
        with object_storage():
            self.run_command('--to=object')
            output = self.run_command('--to=object')
        self.assertNotIn(f'orphan (not copied): {legacy_name}', output)
