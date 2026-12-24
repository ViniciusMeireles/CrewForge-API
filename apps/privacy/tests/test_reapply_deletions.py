from datetime import timedelta
from io import StringIO

from django.core import mail
from django.core.management import CommandError, call_command
from django.test import TestCase
from django.utils import timezone

from apps.accounts.factories.members import MemberFactory
from apps.accounts.factories.users import UserFactory
from apps.accounts.storages import stored_file_storage
from apps.privacy import ledger
from apps.privacy.factories import DeletionRequestFactory
from apps.privacy.models import DeletionRequest


class ReapplyDeletionsTestCase(TestCase):
    def setUp(self):
        self.clear()
        self.addCleanup(self.clear)
        self.user = UserFactory(date_joined=timezone.now() - timedelta(days=30))
        self.write(self.user)
        mail.outbox.clear()

    def clear(self):
        for entry in list(ledger.read_entries()):
            stored_file_storage().delete(entry.name)

    def write(self, user):
        now = timezone.now()
        ledger.write_entry(
            ledger.LedgerEntry('user', user.pk, now - timedelta(days=9), now)
        )

    def run_command(self, **options) -> str:
        output = StringIO()
        with self.captureOnCommitCallbacks(execute=True):
            call_command('reapply_deletions', stdout=output, **options)
        self.user.refresh_from_db()
        return output.getvalue()

    def test_repeats_without_an_email(self):
        self.assertIn('1 of 1 repeated', self.run_command())
        self.assertTrue(self.user.is_anonymized)
        deletion = DeletionRequest.objects.get()
        self.assertEqual(
            (deletion.status, deletion.requested_by), ('completed', 'system')
        )
        self.assertEqual(mail.outbox, [])
        self.assertIn('0 of 0 repeated', self.run_command())

    def test_uses_the_restored_request(self):
        DeletionRequestFactory(user=self.user)
        self.run_command()
        self.assertTrue(self.user.is_anonymized)
        self.assertEqual(DeletionRequest.objects.count(), 1)

    def test_dry_run(self):
        self.assertIn('would be deleted again', self.run_command(dry_run=True))
        self.assertFalse(self.user.is_anonymized)

    def test_skips_a_reused_id(self):
        self.user.date_joined = timezone.now() + timedelta(minutes=1)
        self.user.save()
        self.assertIn('another person', self.run_command())
        self.assertFalse(self.user.is_anonymized)

    def test_a_refused_one_keeps_the_account_closed(self):
        MemberFactory(user=self.user, replace_owner=True, role='owner')
        with self.assertRaises(CommandError):
            self.run_command()
        self.user.refresh_from_db()
        self.assertFalse(self.user.is_anonymized)
        self.assertIsNotNone(self.user.deletion_scheduled_for)
