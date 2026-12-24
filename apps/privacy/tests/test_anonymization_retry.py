from datetime import timedelta
from unittest import mock

from django.db import connections
from django.test import TestCase, TransactionTestCase
from django.utils import timezone

from apps.accounts.factories.invitations import InvitationFactory
from apps.accounts.factories.members import MemberFactory
from apps.accounts.factories.users import UserFactory
from apps.audit.services import record_audit_event
from apps.privacy import anonymization, deletion_runs
from apps.privacy.deletion_runs import (
    deletion_lock,
    run_account_deletion,
)
from apps.privacy.factories import DeletionRequestFactory
from apps.privacy.tasks import run_due_deletions
from apps.privacy.tests.test_anonymization import columns_with

LOGGER = 'apps.privacy.deletion_runs'


class RetryTestCase(TestCase):
    def broken(self, step):
        def fail(purge):
            step(purge)
            raise OSError('unavailable')

        fail.__name__ = step.__name__
        return fail

    def account(self, number):
        user = UserFactory(email=f'former{number}@quintanilha.example')
        MemberFactory(user=user)
        InvitationFactory(email=f'former{number}@quintanilha.example')
        record_audit_event('auth.email.verified', actor_user=user)
        type(user).objects.filter(pk=user.pk).update(
            username=f'zoraide{number}',
            email=f'resumed{number}@quintanilha.example',
        )
        return DeletionRequestFactory(user=user, due=True)

    def test_resumes_after_a_failure_in_each_step(self):
        for number, step in enumerate(anonymization.STEPS):
            with self.subTest(step=step.__name__):
                deletion = self.account(number)
                steps = [
                    self.broken(item) if item is step else item
                    for item in anonymization.STEPS
                ]
                with (
                    mock.patch.object(deletion_runs, 'STEPS', steps),
                    self.assertLogs(LOGGER, 'ERROR') as logs,
                ):
                    self.assertFalse(run_account_deletion(deletion.pk))
                self.assertEqual(logs.records[0].step, step.__name__)
                deletion.refresh_from_db()
                self.assertEqual(
                    (deletion.status, deletion.attempts), ('processing', 1)
                )
                self.assertTrue(run_account_deletion(deletion.pk))
                self.assertEqual(columns_with(['quintanilha', 'zoraide']), {})

    def test_failure_at_the_end(self):
        deletion = self.account(0)
        with (
            mock.patch.object(deletion_runs, 'erase_user', side_effect=OSError),
            self.assertLogs(LOGGER, 'ERROR') as logs,
        ):
            self.assertFalse(run_account_deletion(deletion.pk))
        self.assertEqual(logs.records[0].step, 'finish')
        self.assertTrue(run_account_deletion(deletion.pk))
        self.assertFalse(run_account_deletion(deletion.pk))

    def test_overdue_is_reported(self):
        DeletionRequestFactory(
            status='processing',
            attempts=2,
            scheduled_for=timezone.now() - timedelta(days=2),
        )
        with (
            self.settings(PRIVACY_DELETIONS_ENABLED=False),
            self.assertLogs(LOGGER, 'INFO') as logs,
        ):
            run_due_deletions()
        record = logs.records[0]
        self.assertEqual(record.levelname, 'ERROR')
        self.assertEqual((record.overdue, record.failed), (1, 1))


class LockTestCase(TransactionTestCase):
    def test_second_worker_gives_up(self):
        deletion = DeletionRequestFactory(due=True)
        other = connections.create_connection('default')
        self.addCleanup(other.close)
        with other.cursor() as cursor:
            cursor.execute(
                'SELECT pg_advisory_lock(%s, %s)',
                [deletion_runs.LOCK_NAMESPACE, deletion.pk],
            )
        self.assertFalse(run_account_deletion(deletion.pk))
        other.close()
        with deletion_lock(deletion.pk) as acquired:
            self.assertTrue(acquired)
