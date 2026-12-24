from datetime import timedelta
from unittest import mock

from django.db import transaction
from django.test import TestCase, override_settings
from django.utils import timezone

from apps.accounts.factories.organizations import OrganizationFactory
from apps.accounts.factories.users import UserFactory
from apps.notifications import services
from apps.notifications.catalog import get_type
from apps.notifications.factories import (
    NotificationFactory,
    NotificationPreferenceFactory,
)
from apps.notifications.models import Notification


class NotifyTestCase(TestCase):
    def setUp(self):
        self.organization = OrganizationFactory()
        self.user = UserFactory()

    def test_creates_one_row_per_unique_active_user(self):
        inactive = UserFactory(is_active=False)
        created = services.notify(
            'billing.plan_changed',
            [self.user, self.user, inactive, None],
            organization=self.organization,
            params={'organization': 'Acme', 'plan': 'Pro'},
        )
        self.assertEqual(len(created), 1)
        notification = Notification.objects.get()
        self.assertEqual(notification.user, self.user)
        self.assertEqual(notification.organization, self.organization)
        self.assertIsNone(notification.read_at)

    def test_account_kind_has_no_organization(self):
        services.notify(
            'member.removed', [self.user], organization=self.organization, params={}
        )
        self.assertIsNone(Notification.objects.get().organization)

    def test_organization_kind_without_organization_is_skipped(self):
        self.assertEqual(services.notify('billing.plan_changed', [self.user]), [])
        self.assertFalse(Notification.objects.exists())

    def test_empty_recipients(self):
        self.assertEqual(services.notify('member.removed', []), [])

    def test_failure_is_isolated(self):
        with transaction.atomic():
            with mock.patch.object(
                Notification.objects, 'bulk_create', side_effect=RuntimeError
            ):
                with self.assertLogs('apps.notifications.services', 'ERROR'):
                    result = services.notify('member.removed', [self.user])
            other = UserFactory()
        self.assertEqual(result, [])
        self.assertTrue(type(other).objects.filter(pk=other.pk).exists())

    def test_notification_is_created_even_with_email_off(self):
        NotificationPreferenceFactory(user=self.user, type='member.removed')
        services.notify('member.removed', [self.user])
        self.assertTrue(Notification.objects.exists())


class WantsEmailTestCase(TestCase):
    def setUp(self):
        self.user = UserFactory()

    def test_defaults_to_on(self):
        self.assertTrue(services.wants_email(self.user, get_type('member.removed')))

    def test_optional_off(self):
        NotificationPreferenceFactory(user=self.user, type='member.removed')
        self.assertFalse(services.wants_email(self.user, get_type('member.removed')))

    def test_shared_preference_key(self):
        NotificationPreferenceFactory(user=self.user, type='invitation.answered')
        for key in ('invitation.accepted', 'invitation.declined'):
            self.assertFalse(services.wants_email(self.user, get_type(key)))

    def test_mandatory_ignores_a_stored_row(self):
        NotificationPreferenceFactory(user=self.user, type='billing.invoice_overdue')
        self.assertTrue(
            services.wants_email(self.user, get_type('billing.invoice_overdue'))
        )


class MarkTestCase(TestCase):
    def setUp(self):
        self.user = UserFactory()

    def test_mark_read_is_idempotent(self):
        notification = NotificationFactory(user=self.user)
        queryset = Notification.objects.for_user(self.user)
        services.mark_read(queryset, notification.pk)
        first = Notification.objects.get().read_at
        services.mark_read(queryset, notification.pk)
        self.assertEqual(Notification.objects.get().read_at, first)

    def test_mark_all_read_counts_only_unread(self):
        NotificationFactory.create_batch(2, user=self.user)
        NotificationFactory(user=self.user, read_at=timezone.now())
        self.assertEqual(
            services.mark_all_read(Notification.objects.for_user(self.user)), 2
        )


class PurgeTestCase(TestCase):
    def test_purges_rows_older_than_retention(self):
        old = NotificationFactory()
        recent = NotificationFactory()
        Notification.objects.filter(pk=old.pk).update(
            created_at=timezone.now() - timedelta(days=91)
        )
        Notification.objects.filter(pk=recent.pk).update(
            created_at=timezone.now() - timedelta(days=89)
        )
        with self.assertLogs('apps.notifications.services', 'INFO'):
            self.assertEqual(services.purge_expired(), 1)
        self.assertEqual(
            list(Notification.objects.values_list('pk', flat=True)), [recent.pk]
        )

    @override_settings(NOTIFICATION_RETENTION_DAYS=1)
    def test_purges_in_batches(self):
        NotificationFactory.create_batch(3)
        Notification.objects.update(created_at=timezone.now() - timedelta(days=2))
        with mock.patch.object(services, 'PURGE_BATCH_SIZE', 2):
            self.assertEqual(services.purge_expired(), 3)
        self.assertFalse(Notification.objects.exists())


class TaskTestCase(TestCase):
    def test_task_purges(self):
        from apps.notifications.tasks import purge_notifications

        with mock.patch.object(services, 'purge_expired', return_value=4) as purge:
            with mock.patch('apps.notifications.tasks.purge_expired', purge):
                purge_notifications.apply()
        purge.assert_called_once()

    def test_beat_schedule(self):
        from celery.schedules import crontab
        from django.conf import settings

        entry = settings.CELERY_BEAT_SCHEDULE['purge-notifications']
        self.assertEqual(entry['task'], 'apps.notifications.tasks.purge_notifications')
        self.assertEqual(entry['schedule'], crontab(minute=0, hour=4))
        self.assertEqual(settings.NOTIFICATION_RETENTION_DAYS, 90)
