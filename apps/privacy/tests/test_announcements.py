from unittest.mock import patch

from django.test import TestCase

from apps.accounts.factories.users import UserFactory
from apps.notifications.models import Notification
from apps.privacy.models import LegalAnnouncement
from apps.privacy.tasks import announce_minor_versions
from apps.privacy.tests.helpers import LegalDocumentsMixin


class AnnouncementTestCase(LegalDocumentsMixin, TestCase):
    def setUp(self):
        self.publish(terms=['relevant', 'relevant', 'minor'], privacy=['relevant'])
        self.told = [UserFactory(accepted_terms_version=2) for _ in range(3)]
        UserFactory(accepted_terms_version=1)
        UserFactory(accepted_terms_version=3)
        UserFactory(accepted_terms_version=2, is_active=False)

    def notified(self):
        return list(
            Notification.objects.filter(type='legal.terms_updated')
            .order_by('user_id')
            .values_list('user_id', flat=True)
        )

    def test_one_notification_per_user(self):
        with patch('apps.privacy.announcements.BATCH_SIZE', 2):
            self.assertEqual(announce_minor_versions(), 3)
        self.assertEqual(self.notified(), [user.pk for user in self.told])
        announcement = LegalAnnouncement.objects.get()
        self.assertEqual((announcement.document, announcement.version), ('terms', 3))
        Notification.objects.all().delete()
        self.assertEqual(announce_minor_versions(), 0)
        self.assertEqual(self.notified(), [])

    def test_interrupted_run_does_not_repeat(self):
        Notification.objects.create(
            user=self.told[0], type='legal.terms_updated', params={'version': 3}
        )
        Notification.objects.create(
            user=self.told[1], type='legal.terms_updated', params={'version': 2}
        )
        self.assertEqual(announce_minor_versions(), 2)
        self.assertEqual(self.notified().count(self.told[0].pk), 1)

    def test_failed_batch_is_tried_again(self):
        with patch('apps.privacy.announcements.notify', return_value=[]):
            self.assertEqual(announce_minor_versions(), 0)
        self.assertFalse(LegalAnnouncement.objects.exists())
        self.assertEqual(announce_minor_versions(), 3)

    def test_relevant_version_is_not_announced(self):
        self.publish(terms=['relevant', 'minor', 'relevant'])
        self.assertEqual(announce_minor_versions(), 0)
        self.assertFalse(LegalAnnouncement.objects.exists())

    def test_nothing_published(self):
        self.publish()
        self.assertEqual(announce_minor_versions(), 0)
