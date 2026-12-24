from unittest import mock

from django.core import mail
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework import status as http_status
from rest_framework.test import APITestCase

from apps.accounts.choices import MemberRoleChoices
from apps.accounts.factories.members import MemberFactory
from apps.accounts.factories.users import DEFAULT_PASSWORD
from apps.audit.models.audit_event import AuditEvent
from apps.billing.tests.helpers import FakeGatewayMixin, make_delinquent
from apps.notifications.models import Notification
from apps.platform.tests.test_impersonation import signed_in

URL_NAME = 'accounts:organizations-transfer-ownership'


class TransferOwnershipMixin:
    def setUp(self):
        self.owner = MemberFactory(replace_owner=True, role=MemberRoleChoices.OWNER)
        self.organization = self.owner.organization
        self.target = MemberFactory(
            organization=self.organization, role=MemberRoleChoices.MANAGER
        )

    def client_of(self, member):
        api = signed_in(member.user)
        api.post(reverse('accounts:organizations-login', args=[member.organization_id]))
        return api

    def transfer(self, member=None, api=None, organization=None, **data):
        payload = {
            'member': (member or self.target).pk,
            'current_password': DEFAULT_PASSWORD,
            **data,
        }
        organization = organization or self.organization
        with self.captureOnCommitCallbacks(execute=True):
            return (api or self.client_of(self.owner)).post(
                reverse(URL_NAME, args=[organization.pk]), payload, format='json'
            )

    def roles(self):
        self.owner.refresh_from_db()
        self.target.refresh_from_db()
        return self.owner.role, self.target.role

    def assert_nothing_changed(self):
        self.assertEqual(
            self.roles(), (MemberRoleChoices.OWNER, MemberRoleChoices.MANAGER)
        )


class TransferOwnershipTestCase(TransferOwnershipMixin, APITestCase):
    def test_roles_change_together(self):
        response = self.transfer()
        self.assertEqual(response.status_code, http_status.HTTP_204_NO_CONTENT)
        self.assertEqual(
            self.roles(), (MemberRoleChoices.ADMIN, MemberRoleChoices.OWNER)
        )
        event = AuditEvent.objects.get(action='organization.ownership_transferred')
        self.assertEqual(event.actor_type, 'user')
        self.assertEqual(event.actor_user, self.owner.user)
        self.assertEqual(event.actor_member, self.owner)
        self.assertEqual(event.organization, self.organization)
        self.assertEqual(event.metadata, {})
        self.assertEqual(event.changes[0]['after']['id'], self.target.pk)

    def test_both_are_told(self):
        mail.outbox.clear()
        self.transfer()
        sent = {message.to[0]: message for message in mail.outbox}
        self.assertEqual(set(sent), {self.owner.user.email, self.target.user.email})
        self.assertIn('transferred the ownership', sent[self.target.user.email].body)
        self.assertIn('You transferred', sent[self.owner.user.email].body)
        self.assertEqual(
            set(Notification.objects.values_list('user', 'type')),
            {
                (self.target.user_id, 'organization.ownership_received'),
                (self.owner.user_id, 'organization.ownership_transferred'),
            },
        )

    def test_wrong_password_changes_nothing(self):
        for password in ('wrong', '', None):
            with self.subTest(password=password):
                response = self.transfer(current_password=password)
                self.assertEqual(response.status_code, http_status.HTTP_400_BAD_REQUEST)
                self.assertIn('current_password', str(response.data))
        self.assert_nothing_changed()

    def test_member_unavailable(self):
        inactive = MemberFactory(organization=self.organization, is_active=False)
        foreign = MemberFactory()
        deleted = MemberFactory(organization=self.organization, user__is_active=False)
        scheduled = MemberFactory(
            organization=self.organization,
            user__deletion_scheduled_for=timezone.now(),
        )
        blocked = MemberFactory(
            organization=self.organization, user__blocked_at=timezone.now()
        )
        for member in (inactive, foreign, deleted, scheduled, blocked, self.owner):
            with self.subTest(member=member):
                response = self.transfer(member)
                self.assertEqual(response.status_code, http_status.HTTP_409_CONFLICT)
                self.assertEqual(
                    response.data['error']['details']['reason'], 'member_unavailable'
                )
        self.assert_nothing_changed()

    def test_another_organization_is_refused(self):
        other = MemberFactory(
            user=self.owner.user, replace_owner=True, role=MemberRoleChoices.OWNER
        )
        target = MemberFactory(organization=other.organization)
        response = self.transfer(target, organization=other.organization)
        self.assertIn(
            response.status_code,
            (http_status.HTTP_403_FORBIDDEN, http_status.HTTP_404_NOT_FOUND),
        )
        other.refresh_from_db()
        self.assertEqual(other.role, MemberRoleChoices.OWNER)

    def test_without_the_organization_context(self):
        response = self.transfer(api=signed_in(self.owner.user))
        self.assertEqual(response.status_code, http_status.HTTP_403_FORBIDDEN)
        self.assert_nothing_changed()

    def test_anonymous_is_refused(self):
        response = self.transfer(api=self.client)
        self.assertEqual(response.status_code, http_status.HTTP_401_UNAUTHORIZED)

    def test_repeated_passwords_are_throttled(self):
        api = self.client_of(self.owner)
        with mock.patch.multiple(
            'rest_framework.throttling.ScopedRateThrottle',
            allow_request=mock.Mock(return_value=False),
            wait=mock.Mock(return_value=60),
        ):
            response = self.transfer(api=api)
            self.assertEqual(
                response.status_code, http_status.HTTP_429_TOO_MANY_REQUESTS
            )
            response = api.get(reverse('accounts:organizations-list'))
            self.assertEqual(response.status_code, http_status.HTTP_200_OK)


class TransferMatrixTests(TransferOwnershipMixin, APITestCase):
    def test_only_the_owner_transfers(self):
        for role in (
            MemberRoleChoices.ADMIN,
            MemberRoleChoices.MANAGER,
            MemberRoleChoices.MEMBER,
        ):
            with self.subTest(role=role):
                member = MemberFactory(organization=self.organization, role=role)
                response = self.transfer(api=self.client_of(member))
                self.assertEqual(response.status_code, http_status.HTTP_403_FORBIDDEN)
        self.assert_nothing_changed()

    def test_inactive_owner_is_refused(self):
        api = self.client_of(self.owner)
        self.owner.is_active = False
        self.owner.save()
        response = self.transfer(api=api)
        self.assertEqual(response.status_code, http_status.HTTP_404_NOT_FOUND)
        self.assertEqual(self.roles()[1], MemberRoleChoices.MANAGER)


@override_settings(BILLING_DELINQUENCY_ENABLED=True)
class DelinquentTransferTestCase(FakeGatewayMixin, TransferOwnershipMixin, APITestCase):
    def test_refused_while_restricted(self):
        make_delinquent(self.organization, 'restricted')
        response = self.transfer()
        self.assertEqual(response.data['error']['code'], 'BILLING_RESTRICTED')
        self.assert_nothing_changed()

    def test_refused_while_suspended(self):
        make_delinquent(self.organization, 'suspended')
        response = self.transfer()
        self.assertEqual(response.data['error']['code'], 'BILLING_SUSPENDED')
        self.assert_nothing_changed()
