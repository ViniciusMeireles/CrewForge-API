from django.urls import reverse
from rest_framework import status as http_status
from rest_framework.test import APITestCase

from apps.accounts.factories.members import MemberFactory
from apps.accounts.factories.organizations import OrganizationFactory
from apps.accounts.factories.users import UserFactory
from apps.accounts.tests.mixins import APITestCaseMixin
from apps.audit.choices import AuditActionChoices
from apps.audit.models.audit_event import AuditEvent
from apps.notifications.models import NotificationPreference
from apps.platform.tests.test_impersonation import REASON, signed_in

URL = 'notifications:users-me-notification-preferences'


class PreferencesTestCase(APITestCaseMixin, APITestCase):
    def setUp(self):
        self.user = UserFactory()
        self.client.force_authenticate(user=self.user)

    def put(self, preferences):
        return self.client.put(
            reverse(URL), {'preferences': preferences}, format='json'
        )

    def by_type(self, response) -> dict:
        return {item['type']: item for item in response.data['preferences']}

    def test_get_lists_every_row_with_defaults(self):
        response = self.client.get(reverse(URL))
        self.assertEqual(response.status_code, http_status.HTTP_200_OK)
        rows = self.by_type(response)
        self.assertEqual(len(rows), 15)
        self.assertEqual(
            rows['billing.payment_confirmed'],
            {
                'type': 'billing.payment_confirmed',
                'category': 'billing',
                'label': 'Payment confirmed',
                'mandatory': False,
                'email': True,
            },
        )
        self.assertTrue(rows['billing.invoice_overdue']['mandatory'])
        self.assertEqual(rows['invitation.answered']['label'], 'Invitation answered')

    def test_put_turns_email_off_and_audits_it(self):
        response = self.put(
            [
                {'type': 'billing.payment_confirmed', 'email': False},
                {'type': 'member.removed', 'email': True},
            ]
        )
        self.assertEqual(response.status_code, http_status.HTTP_200_OK)
        self.assertFalse(self.by_type(response)['billing.payment_confirmed']['email'])
        self.assertEqual(
            list(NotificationPreference.objects.values_list('type', 'email')),
            [('billing.payment_confirmed', False)],
        )
        event = AuditEvent.objects.get(
            action=AuditActionChoices.USER_NOTIFICATION_PREFERENCES_UPDATED
        )
        self.assertEqual(event.subject_user_id, self.user.pk)
        self.assertIsNone(event.organization_id)
        self.assertEqual(
            event.changes,
            [{'field': 'billing.payment_confirmed', 'before': True, 'after': False}],
        )
        activity = self.client.get(reverse('accounts:users-me-activity'))
        result = activity.data['results'][0]
        self.assertEqual(result['action'], event.action)
        self.assertEqual(result['changes'][0]['field_display'], 'Payment confirmed')

    def test_noop_put_records_nothing(self):
        response = self.put([{'type': 'member.removed', 'email': True}])
        self.assertEqual(response.status_code, http_status.HTTP_200_OK)
        self.assertFalse(AuditEvent.objects.exists())

    def test_invalid_items_are_rejected(self):
        for preferences in (
            [{'type': 'billing.invoice_overdue', 'email': False}],
            [{'type': 'nope', 'email': False}],
            [{'type': 'invitation.received', 'email': False}],
            [
                {'type': 'member.removed', 'email': False},
                {'type': 'member.removed', 'email': True},
            ],
            [{'type': 'member.removed', 'email': 'maybe'}],
        ):
            with self.subTest(preferences=preferences):
                response = self.put(preferences)
                self.assertEqual(response.status_code, http_status.HTTP_400_BAD_REQUEST)
        self.assertFalse(NotificationPreference.objects.exists())

    def test_available_with_organization_context(self):
        organization = OrganizationFactory()
        self.client.force_authenticate(member=organization.owner)
        self.assertEqual(self.client.get(reverse(URL)).status_code, 200)

    def test_unauthenticated(self):
        self.client.force_authenticate(user=None)
        self.assertEqual(self.client.get(reverse(URL)).status_code, 401)
        self.assertEqual(self.put([]).status_code, 401)


class PreferencesImpersonationTestCase(APITestCase):
    def test_put_is_refused(self):
        target = MemberFactory().user
        client = signed_in(UserFactory(platform_role='support'))
        client.post(
            reverse('platform:users-impersonate', args=[target.id]),
            data={'reason': REASON},
            format='json',
        )
        self.assertEqual(client.get(reverse(URL)).status_code, 200)
        response = client.put(
            reverse(URL),
            {'preferences': [{'type': 'member.removed', 'email': False}]},
            format='json',
        )
        self.assertEqual(response.status_code, http_status.HTTP_403_FORBIDDEN)
        self.assertFalse(NotificationPreference.objects.exists())
