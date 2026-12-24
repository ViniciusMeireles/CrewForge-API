from datetime import timedelta
from unittest import mock

from django.core import mail
from django.urls import reverse
from django.utils import timezone
from rest_framework import status as http_status
from rest_framework.test import APIClient, APIRequestFactory, APITestCase

from apps.accounts.choices import MemberRoleChoices
from apps.accounts.factories.members import MemberFactory
from apps.accounts.factories.users import DEFAULT_PASSWORD, UserFactory
from apps.accounts.services.ownership import transfer_ownership
from apps.accounts.tokens import VersionedRefreshToken
from apps.audit.models.audit_event import AuditEvent
from apps.platform.tests.test_impersonation import REASON, signed_in
from apps.platform.tests.test_user_actions import Device, sign_in
from apps.privacy.factories import DeletionRequestFactory
from apps.privacy.models import DeletionRequest

URL = reverse('privacy:account-deletion')
CANCEL_URL = reverse('privacy:account-deletion-cancel')
SESSION_URL = reverse('accounts:session')


class DeletionViewTestCase(APITestCase):
    def setUp(self):
        self.member = MemberFactory(role=MemberRoleChoices.ADMIN)
        self.user = self.member.user
        self.api = signed_in(self.user)
        mail.outbox.clear()

    def delete(self, password=DEFAULT_PASSWORD, api=None):
        with self.captureOnCommitCallbacks(execute=True):
            return (api or self.api).post(
                URL, {'current_password': password}, format='json'
            )

    def cancel(self, api):
        with self.captureOnCommitCallbacks(execute=True):
            return api.post(CANCEL_URL)

    def signed_in_again(self):
        response = sign_in(self.user)
        self.assertEqual(response.status_code, http_status.HTTP_200_OK)
        self.user.refresh_from_db()
        api = APIClient()
        token = VersionedRefreshToken.for_user(self.user).access_token
        api.credentials(HTTP_AUTHORIZATION=f'Bearer {token}')
        return api

    def assert_conflict(self, response, reason):
        self.assertEqual(response.status_code, http_status.HTTP_409_CONFLICT)
        details = response.data['error']['details']
        self.assertEqual(details['reason'], reason)
        return details

    def assert_not_scheduled(self):
        self.user.refresh_from_db()
        self.assertIsNone(self.user.deletion_scheduled_for)
        self.assertFalse(DeletionRequest.objects.exists())

    def test_state(self):
        response = self.api.get(URL)
        self.assertIsNone(response.data['scheduled'])
        self.assertEqual(response.data['organizations'], [])
        self.assertIs(response.data['has_platform_role'], False)
        self.assertIsNotNone(response.data['effective_at'])

    def test_schedules_and_ends_sessions(self):
        response = self.delete()
        self.assertEqual(response.status_code, http_status.HTTP_201_CREATED)
        self.assertEqual(response.data['requested_by'], 'holder')
        deletion = DeletionRequest.objects.get()
        self.user.refresh_from_db()
        self.assertEqual(self.user.deletion_scheduled_for, deletion.scheduled_for)
        self.assertAlmostEqual(
            deletion.scheduled_for,
            timezone.now() + timedelta(days=7),
            delta=timedelta(minutes=1),
        )
        self.assertTrue(response.cookies)
        self.assertTrue(all(not c.value for c in response.cookies.values()))
        self.assertIn('will be deleted on', mail.outbox[0].subject)
        self.assertEqual(mail.outbox[0].to, [self.user.email])
        event = AuditEvent.objects.get(action='user.deletion.requested')
        self.assertEqual((event.subject_user, event.actor_type), (self.user, 'user'))

    def test_old_tokens_are_refused(self):
        device = Device(self.user)
        self.delete()
        self.assertEqual(
            device.session().status_code, http_status.HTTP_401_UNAUTHORIZED
        )
        self.assertEqual(
            device.refresh_tokens().status_code, http_status.HTTP_401_UNAUTHORIZED
        )

    def test_wrong_password(self):
        response = self.delete('wrong')
        self.assertEqual(response.status_code, http_status.HTTP_400_BAD_REQUEST)
        self.assert_not_scheduled()

    def test_anonymous(self):
        for url in (URL, CANCEL_URL):
            response = self.client.post(url)
            self.assertEqual(response.status_code, http_status.HTTP_401_UNAUTHORIZED)

    def test_owner_is_refused_with_the_organizations(self):
        owned = MemberFactory(
            user=self.user, replace_owner=True, role=MemberRoleChoices.OWNER
        )
        MemberFactory(
            user=self.user,
            replace_owner=True,
            role=MemberRoleChoices.OWNER,
            organization__is_active=False,
        )
        details = self.assert_conflict(self.delete(), 'owns_organizations')
        organization = owned.organization
        self.assertEqual(
            list(details['organizations']),
            [{'id': organization.pk, 'name': organization.name}],
        )
        state = self.api.get(URL).data
        self.assertEqual(
            [dict(entry) for entry in state['organizations']],
            [
                {
                    'id': organization.pk,
                    'name': organization.name,
                    'is_suspended': False,
                }
            ],
        )
        self.assert_not_scheduled()

    def test_accepted_after_the_transfer(self):
        owned = MemberFactory(
            user=self.user, replace_owner=True, role=MemberRoleChoices.OWNER
        )
        heir = MemberFactory(organization=owned.organization)
        self.assert_conflict(self.delete(), 'owns_organizations')
        request = APIRequestFactory().post('/')
        request.user = self.user
        request.session = {}
        transfer_ownership(
            request, owned.organization, member_id=heir.pk, by_owner=True
        )
        self.assertEqual(self.delete().status_code, http_status.HTTP_201_CREATED)

    def test_platform_role_is_refused(self):
        self.user.platform_role = 'support'
        self.user.save()
        self.assert_conflict(self.delete(), 'platform_role')
        self.assert_not_scheduled()

    def test_already_scheduled(self):
        DeletionRequestFactory(user=self.user)
        self.assert_conflict(self.delete(), 'already_scheduled')

    def test_limited_access(self):
        self.delete()
        api = self.signed_in_again()
        session = api.get(SESSION_URL).data
        self.assertEqual(session['account_deletion']['requested_by'], 'holder')
        self.assertEqual(session['organizations'], [])
        self.assertIsNone(session['organization'])
        self.assertIsNone(session['member'])
        login = reverse(
            'accounts:organizations-login', args=[self.member.organization_id]
        )
        for response in (api.post(login), api.get(reverse('accounts:users-me'))):
            self.assertEqual(response.status_code, http_status.HTTP_403_FORBIDDEN)
            self.assertEqual(
                response.data['error']['code'], 'ACCOUNT_DELETION_SCHEDULED'
            )
        self.assertIsNotNone(api.get(URL).data['scheduled'])

    def test_cancel_restores_access(self):
        self.delete()
        mail.outbox.clear()
        api = self.signed_in_again()
        response = self.cancel(api)
        self.assertEqual(response.status_code, http_status.HTTP_204_NO_CONTENT)
        self.assertEqual(DeletionRequest.objects.get().status, 'canceled')
        self.assertEqual(mail.outbox[0].subject, 'Your account will not be deleted')
        self.assertTrue(
            AuditEvent.objects.filter(action='user.deletion.canceled').exists()
        )
        login = reverse(
            'accounts:organizations-login', args=[self.member.organization_id]
        )
        response = api.post(login)
        self.assertEqual(response.status_code, http_status.HTTP_200_OK)
        self.assertIsNone(response.data['account_deletion'])
        self.assertEqual(self.delete(api=api).status_code, http_status.HTTP_201_CREATED)

    def test_cancel_refusals(self):
        self.assert_conflict(self.cancel(self.api), 'not_scheduled')
        DeletionRequestFactory(user=self.user, status='processing')
        self.assert_conflict(self.cancel(self.api), 'deletion_started')

    def test_only_requests_are_throttled(self):
        with mock.patch.multiple(
            'rest_framework.throttling.ScopedRateThrottle',
            allow_request=mock.Mock(return_value=False),
            wait=mock.Mock(return_value=60),
        ):
            self.assertEqual(
                self.delete().status_code, http_status.HTTP_429_TOO_MANY_REQUESTS
            )
            self.assertEqual(self.api.get(URL).status_code, http_status.HTTP_200_OK)

    def test_refused_while_impersonating(self):
        staff = signed_in(UserFactory(platform_role='admin'))
        staff.post(
            reverse('platform:users-impersonate', args=[self.user.pk]),
            {'reason': REASON},
            format='json',
        )
        response = self.delete(api=staff)
        self.assertEqual(response.data['error']['code'], 'READ_ONLY_IMPERSONATION')
        self.assert_not_scheduled()

    def test_signing_in_does_not_cancel(self):
        DeletionRequestFactory(user=self.user)
        self.assertEqual(sign_in(self.user).status_code, http_status.HTTP_200_OK)
        self.assertEqual(DeletionRequest.objects.get().status, 'scheduled')
        self.assertEqual(
            APIClient().get(SESSION_URL).status_code, http_status.HTTP_401_UNAUTHORIZED
        )
