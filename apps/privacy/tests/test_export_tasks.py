from datetime import timedelta
from unittest import mock

from celery.exceptions import SoftTimeLimitExceeded
from django.core import mail
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.accounts.factories.files import StoredFileFactory
from apps.accounts.factories.members import MemberFactory
from apps.accounts.storages import stored_file_storage
from apps.billing.selectors import used_storage_bytes
from apps.notifications.models import Notification
from apps.privacy.exports.generation import STALE_AFTER
from apps.privacy.factories import DataExportFactory
from apps.privacy.tasks import expire_exports, generate_export
from apps.privacy.tests.test_export_views import stored_export

WRITE = 'apps.privacy.exports.generation.write_user_archive'


class ExportTaskTestCase(TestCase):
    def setUp(self):
        self.member = MemberFactory()
        self.user = self.member.user
        mail.outbox.clear()

    def generate(self, export):
        with self.captureOnCommitCallbacks(execute=True):
            generate_export(str(export.uuid))
        export.refresh_from_db()

    def types(self):
        return list(
            Notification.objects.filter(user=self.user).values_list('type', flat=True)
        )

    def test_ready_and_notified(self):
        export = DataExportFactory(requester=self.user)
        self.generate(export)
        self.assertEqual(export.status, 'ready')
        self.assertEqual(export.expires_at - export.finished_at, timedelta(days=7))
        storage = stored_file_storage()
        self.assertTrue(export.file_name.startswith('private/exports/'))
        self.assertEqual(storage.size(export.file_name), export.size)
        self.assertEqual(self.types(), ['export.ready'])
        self.assertEqual(mail.outbox[0].subject, 'Your data export is ready')
        self.assertEqual(mail.outbox[0].to, [self.user.email])

    def test_failures(self):
        for error, failure in (
            (OSError('disk'), 'error'),
            (SoftTimeLimitExceeded(), 'timeout'),
        ):
            with self.subTest(failure), mock.patch(WRITE, side_effect=error):
                export = DataExportFactory(requester=self.user)
                with self.assertLogs('apps.privacy.exports.generation', 'ERROR'):
                    self.generate(export)
                self.assertEqual((export.status, export.failure), ('failed', failure))
        self.assertEqual(self.types(), ['export.failed', 'export.failed'])
        self.assertEqual(mail.outbox[0].subject, "We couldn't prepare your data export")

    @override_settings(DATA_EXPORT_MAX_MB=0)
    def test_too_large(self):
        StoredFileFactory(owner=self.user)
        export = DataExportFactory(requester=self.user)
        with self.assertLogs('apps.privacy.exports.generation', 'ERROR'):
            self.generate(export)
        self.assertEqual(export.failure, 'too_large')

    def test_object_is_removed_when_the_export_failed_meanwhile(self):
        export = DataExportFactory(requester=self.user)

        def fail_meanwhile(user, output):
            type(export).objects.update(status='failed')

        with mock.patch(WRITE, side_effect=fail_meanwhile):
            self.generate(export)
        self.assertEqual((export.status, export.file_name), ('failed', ''))
        _folders, names = stored_file_storage().listdir('private/exports')
        self.assertNotIn(f'{export.uuid}.zip', names)

    def test_finished_export_is_not_generated_again(self):
        export = DataExportFactory(requester=self.user, ready=True)
        with mock.patch(WRITE) as write:
            self.generate(export)
        write.assert_not_called()

    def test_expired_object_and_row(self):
        expired = stored_export(self.user, expires_at=timezone.now())
        valid = stored_export(self.user)
        name = expired.file_name
        expire_exports()
        expired.refresh_from_db()
        valid.refresh_from_db()
        self.assertEqual((expired.status, valid.status), ('expired', 'ready'))
        self.assertFalse(stored_file_storage().exists(name))
        self.assertTrue(stored_file_storage().exists(valid.file_name))

    def test_storage_error_keeps_the_row_for_the_next_run(self):
        export = stored_export(self.user, expires_at=timezone.now())
        with (
            mock.patch(
                'apps.privacy.exports.generation.delete_object', side_effect=OSError
            ),
            self.assertLogs('apps.privacy.exports.generation', 'ERROR'),
        ):
            expire_exports()
        export.refresh_from_db()
        self.assertEqual(export.status, 'ready')

    def test_lost_export_fails_with_a_notice(self):
        lost = DataExportFactory(
            requester=self.user,
            requested_at=timezone.now() - STALE_AFTER - timedelta(minutes=1),
        )
        running = DataExportFactory()
        with self.assertLogs('apps.privacy.exports.generation', 'ERROR'):
            expire_exports()
        lost.refresh_from_db()
        running.refresh_from_db()
        self.assertEqual((lost.status, running.status), ('failed', 'in_progress'))
        self.assertEqual(self.types(), ['export.failed'])

    def test_storage_quota_is_unchanged(self):
        StoredFileFactory(owner=self.user, organization=self.member.organization)
        before = used_storage_bytes(self.member.organization)
        self.generate(DataExportFactory(requester=self.user))
        self.assertEqual(used_storage_bytes(self.member.organization), before)
