from django.urls import reverse
from rest_framework import status as http_status
from rest_framework.test import APITestCase

from apps.accounts.choices import MemberRoleChoices
from apps.accounts.tests.mixins import APITestCaseMixin
from apps.notifications.factories import NotificationPreferenceFactory
from apps.notifications.models import Notification
from apps.notifications.tests.helpers import OrganizationSetupMixin, queued


class MemberTriggerTestCase(OrganizationSetupMixin, APITestCaseMixin, APITestCase):
    def setUp(self):
        self.make_organization()
        self.client.force_authenticate(member=self.owner)

    def update_role(self, member, role):
        with self.capture_emails() as apply_async:
            response = self.client.patch(
                reverse('accounts:members-update-role', args=[member.pk]),
                {'role': role},
                format='json',
            )
        self.assertEqual(response.status_code, http_status.HTTP_200_OK)
        return apply_async

    def test_role_changed_notifies_the_member(self):
        apply_async = self.update_role(self.member, MemberRoleChoices.MANAGER)
        notification = Notification.objects.get()
        self.assertEqual(notification.user, self.member.user)
        self.assertEqual(notification.type, 'member.role_changed')
        self.assertEqual(notification.organization, self.organization)
        self.assertEqual(
            notification.params,
            {'organization': 'Acme Inc', 'previous_role': 'member', 'role': 'manager'},
        )
        self.assertEqual(
            queued(apply_async),
            [
                (
                    'RoleChangedEmail',
                    [self.member.user.email],
                    {
                        'organization_name': 'Acme Inc',
                        'previous_role': 'member',
                        'role': 'manager',
                    },
                )
            ],
        )

    def test_same_role_notifies_nobody(self):
        self.update_role(self.member, MemberRoleChoices.MEMBER)
        self.assertFalse(Notification.objects.exists())

    def test_role_changed_email_off(self):
        NotificationPreferenceFactory(user=self.member.user, type='member.role_changed')
        apply_async = self.update_role(self.member, MemberRoleChoices.MANAGER)
        self.assertEqual(queued(apply_async), [])
        self.assertTrue(Notification.objects.exists())

    def test_removed_is_an_account_notification(self):
        with self.capture_emails() as apply_async:
            response = self.client.delete(
                reverse('accounts:members-detail', args=[self.member.pk])
            )
        self.assertEqual(response.status_code, http_status.HTTP_204_NO_CONTENT)
        notification = Notification.objects.get()
        self.assertEqual(notification.user, self.member.user)
        self.assertEqual(notification.type, 'member.removed')
        self.assertIsNone(notification.organization)
        self.assertEqual(notification.params, {'organization': 'Acme Inc'})
        self.assertEqual(
            [name for name, _, _ in queued(apply_async)], ['MemberRemovedEmail']
        )
