from django.urls import reverse
from django.utils import timezone
from rest_framework import status as http_status
from rest_framework.test import APITestCase

from apps.accounts.choices import MemberRoleChoices
from apps.accounts.factories.members import MemberFactory
from apps.accounts.factories.organizations import OrganizationFactory
from apps.accounts.factories.users import UserFactory
from apps.accounts.tests.mixins import APITestCaseMixin
from apps.notifications.factories import NotificationFactory
from apps.notifications.models import Notification
from apps.platform.tests.test_impersonation import REASON, signed_in

LIST = 'notifications:notifications-list'
COUNT = 'notifications:notifications-unread-count'
READ = 'notifications:notifications-read'
READ_ALL = 'notifications:notifications-read-all'


class NotificationViewsTestCase(APITestCaseMixin, APITestCase):
    def setUp(self):
        self.organization = OrganizationFactory(name='Acme Inc')
        self.member = self.organization.owner
        self.user = self.member.user
        self.other_organization = OrganizationFactory(name='Globex')
        MemberFactory(
            organization=self.other_organization,
            user=self.user,
            role=MemberRoleChoices.MEMBER,
        )
        self.account = NotificationFactory(user=self.user, type='member.removed')
        self.own = NotificationFactory(user=self.user, organization=self.organization)
        self.foreign = NotificationFactory(
            user=self.user, organization=self.other_organization
        )
        self.someone_else = NotificationFactory(organization=self.organization)
        self.client.force_authenticate(member=self.member)

    def ids(self, response) -> list[int]:
        return [item['id'] for item in response.data['results']]

    def test_list_shows_account_and_session_organization(self):
        response = self.client.get(reverse(LIST))
        self.assertEqual(response.status_code, http_status.HTTP_200_OK)
        self.assertEqual(self.ids(response), [self.own.pk, self.account.pk])
        item = response.data['results'][0]
        self.assertEqual(
            set(item),
            {
                'id',
                'type',
                'category',
                'title',
                'text',
                'link',
                'organization',
                'is_read',
                'read_at',
                'created_at',
            },
        )
        self.assertEqual(item['title'], 'Payment confirmed for Acme Inc')
        self.assertEqual(item['category'], 'billing')
        self.assertEqual(item['link'], '/management/billing')
        self.assertEqual(
            item['organization'], {'id': self.organization.pk, 'name': 'Acme Inc'}
        )
        self.assertIsNone(response.data['results'][1]['organization'])

    def test_list_without_context_is_account_only(self):
        self.client.logout()
        self.client.force_authenticate(user=self.user)
        response = self.client.get(reverse(LIST))
        self.assertEqual(self.ids(response), [self.account.pk])
        self.assertEqual(self.client.get(reverse(COUNT)).data, {'count': 1})

    def test_unread_filter_and_page_size(self):
        self.own.read_at = timezone.now()
        self.own.save()
        response = self.client.get(reverse(LIST), {'unread': 'true'})
        self.assertEqual(self.ids(response), [self.account.pk])
        response = self.client.get(reverse(LIST), {'unread': 'false'})
        self.assertEqual(self.ids(response), [self.own.pk])
        response = self.client.get(reverse(LIST), {'page_size': 1})
        self.assertEqual(response.data['count'], 2)
        self.assertEqual(len(response.data['results']), 1)

    def test_unknown_types_are_hidden(self):
        NotificationFactory(user=self.user, type='removed.type')
        self.assertEqual(len(self.ids(self.client.get(reverse(LIST)))), 2)

    def test_unread_count(self):
        self.assertEqual(self.client.get(reverse(COUNT)).data, {'count': 2})

    def test_read_is_idempotent(self):
        url = reverse(READ, args=[self.own.pk])
        self.assertEqual(self.client.post(url).status_code, 204)
        self.assertEqual(self.client.post(url).status_code, 204)
        self.own.refresh_from_db()
        self.assertIsNotNone(self.own.read_at)
        self.assertEqual(self.client.get(reverse(COUNT)).data, {'count': 1})

    def test_read_other_user_or_other_organization_is_404(self):
        for notification in (self.someone_else, self.foreign):
            response = self.client.post(reverse(READ, args=[notification.pk]))
            self.assertEqual(response.status_code, http_status.HTTP_404_NOT_FOUND)
            notification.refresh_from_db()
            self.assertIsNone(notification.read_at)

    def test_read_with_a_non_numeric_id_is_404(self):
        response = self.client.post(reverse(READ, args=['abc']))
        self.assertEqual(response.status_code, http_status.HTTP_404_NOT_FOUND)

    def test_read_all_only_visible(self):
        response = self.client.post(reverse(READ_ALL))
        self.assertEqual(response.data, {'updated': 2})
        self.foreign.refresh_from_db()
        self.someone_else.refresh_from_db()
        self.assertIsNone(self.foreign.read_at)
        self.assertIsNone(self.someone_else.read_at)

    def test_inactive_member_hides_organization_notifications(self):
        other = MemberFactory(organization=self.organization)
        mine = NotificationFactory(user=other.user, organization=self.organization)
        self.client.force_authenticate(member=other)
        self.assertEqual(self.ids(self.client.get(reverse(LIST))), [mine.pk])
        other.inactivate()
        self.assertEqual(self.ids(self.client.get(reverse(LIST))), [])

    def test_language_follows_the_request(self):
        response = self.client.get(reverse(LIST), HTTP_ACCEPT_LANGUAGE='pt-BR')
        self.assertEqual(
            response.data['results'][0]['title'], 'Pagamento confirmado para Acme Inc'
        )

    def test_unauthenticated(self):
        self.client.force_authenticate(user=None)
        for method, name, args in (
            ('get', LIST, []),
            ('get', COUNT, []),
            ('post', READ, [self.own.pk]),
            ('post', READ_ALL, []),
        ):
            response = getattr(self.client, method)(reverse(name, args=args))
            self.assertEqual(response.status_code, http_status.HTTP_401_UNAUTHORIZED)


class NotificationBillingStateTestCase(APITestCaseMixin, APITestCase):
    def test_available_while_billing_restricted_or_suspended(self):
        from unittest import mock

        from apps.billing.enforcement import RESTRICTED, SUSPENDED

        organization = OrganizationFactory()
        notification = NotificationFactory(
            user=organization.owner.user, organization=organization
        )
        self.client.force_authenticate(member=organization.owner)
        for state in (RESTRICTED, SUSPENDED):
            with self.subTest(state=state):
                with mock.patch(
                    'apps.accounts.mixins.requests.organization_status',
                    return_value=state,
                ):
                    self.assertEqual(self.client.get(reverse(LIST)).status_code, 200)
                    response = self.client.post(reverse(READ, args=[notification.pk]))
                    self.assertEqual(response.status_code, 204)


class NotificationImpersonationTestCase(APITestCase):
    def setUp(self):
        self.organization = OrganizationFactory()
        self.target = MemberFactory(
            organization=self.organization, role=MemberRoleChoices.ADMIN
        ).user
        self.notification = NotificationFactory(user=self.target)
        self.staff = UserFactory(platform_role='support')
        self.client = signed_in(self.staff)
        response = self.client.post(
            reverse('platform:users-impersonate', args=[self.target.id]),
            data={'reason': REASON},
            format='json',
        )
        self.assertEqual(response.status_code, http_status.HTTP_200_OK)

    def test_reads_the_target_and_refuses_writes(self):
        response = self.client.get(reverse(LIST))
        self.assertEqual(
            [item['id'] for item in response.data['results']], [self.notification.pk]
        )
        for url in (
            reverse(READ, args=[self.notification.pk]),
            reverse(READ_ALL),
        ):
            response = self.client.post(url)
            self.assertEqual(response.status_code, http_status.HTTP_403_FORBIDDEN)
            self.assertEqual(response.data['error']['code'], 'READ_ONLY_IMPERSONATION')
        self.assertFalse(Notification.objects.filter(read_at__isnull=False).exists())


class NotificationFreePlanTestCase(APITestCaseMixin, APITestCase):
    def test_free_plan(self):
        organization = self.new_account()
        NotificationFactory(user=organization.owner.user, organization=organization)
        self.assertEqual(self.client.get(reverse(COUNT)).data, {'count': 1})
