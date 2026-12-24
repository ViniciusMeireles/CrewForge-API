from django.core import mail
from django.urls import reverse
from rest_framework import status as http_status
from rest_framework.test import APITestCase

from apps.accounts.choices import MemberRoleChoices
from apps.accounts.factories.members import MemberFactory
from apps.accounts.factories.users import UserFactory
from apps.audit.models.audit_event import AuditEvent
from apps.platform.tests.test_impersonation import signed_in
from apps.platform.tests.test_user_actions import Device
from apps.privacy.deletion_runs import run_account_deletion
from apps.privacy.factories import DeletionRequestFactory

LIST_URL = reverse('platform:deletions-list')


class PlatformDeletionTestCase(APITestCase):
    def setUp(self):
        self.admin = UserFactory(platform_role='admin', first_name='Bia')
        self.support = UserFactory(platform_role='support')
        self.member = MemberFactory()
        self.target = self.member.user
        self.api = signed_in(self.admin)

    def act(self, name, api=None, target=None, reason='Requested by phone'):
        url = reverse(f'platform:users-{name}', args=[(target or self.target).pk])
        with self.captureOnCommitCallbacks(execute=True):
            return (api or self.api).post(url, {'reason': reason}, format='json')

    def completed(self):
        deletion = DeletionRequestFactory(due=True)
        self.assertTrue(run_account_deletion(deletion.pk))
        return deletion

    def test_admin_schedules_and_cancels(self):
        device = Device(self.target)
        mail.outbox.clear()
        response = self.act('schedule-deletion')
        self.assertEqual(response.status_code, http_status.HTTP_200_OK)
        detail = response.data['deletion']
        self.assertEqual(detail['requested_by'], 'platform')
        self.assertEqual(detail['requested_by_label'], self.admin.full_name)
        self.assertEqual(detail['reason'], 'Requested by phone')
        self.assertFalse(response.data['can_impersonate'])
        self.assertEqual(
            device.session().status_code, http_status.HTTP_401_UNAUTHORIZED
        )
        self.assertEqual(mail.outbox[0].to, [self.target.email])
        event = AuditEvent.objects.get(action='user.deletion.requested')
        self.assertEqual(event.actor_type, 'platform')
        self.assertEqual(event.subject_user, self.target)
        self.assertEqual(event.metadata, {'reason': 'Requested by phone'})

        response = self.act('cancel-deletion')
        self.assertEqual(response.status_code, http_status.HTTP_200_OK)
        self.assertIsNone(response.data['deletion'])
        self.assertTrue(response.data['can_impersonate'])

    def test_reason_is_required(self):
        for name in ('schedule-deletion', 'cancel-deletion'):
            for reason in ('', 'x' * 501):
                with self.subTest(name=name, size=len(reason)):
                    self.assertEqual(
                        self.act(name, reason=reason).status_code,
                        http_status.HTTP_400_BAD_REQUEST,
                    )

    def test_only_admins_act(self):
        for user in (self.support, UserFactory()):
            for name in ('schedule-deletion', 'cancel-deletion'):
                with self.subTest(role=user.platform_role, name=name):
                    self.assertEqual(
                        self.act(name, api=signed_in(user)).status_code,
                        http_status.HTTP_403_FORBIDDEN,
                    )

    def test_refusals(self):
        owner = MemberFactory(replace_owner=True, role=MemberRoleChoices.OWNER).user
        for target, name, reason in (
            (owner, 'schedule-deletion', 'owns_organizations'),
            (self.support, 'schedule-deletion', 'platform_role'),
            (self.target, 'cancel-deletion', 'not_scheduled'),
        ):
            with self.subTest(reason):
                response = self.act(name, target=target)
                self.assertEqual(response.status_code, http_status.HTTP_409_CONFLICT)
                self.assertEqual(response.data['error']['details']['reason'], reason)

    def test_blocked_user_can_be_scheduled(self):
        blocked = UserFactory(blocked=True)
        response = self.act('schedule-deletion', target=blocked)
        self.assertEqual(response.status_code, http_status.HTTP_200_OK)

    def test_anonymized_user(self):
        user = self.completed().user
        url = reverse('platform:users-detail', args=[user.pk])
        data = self.api.get(url).data
        self.assertTrue(data['is_anonymized'])
        self.assertEqual(
            (data['can_impersonate'], data['can_block'], data['deletion']),
            (False, False, None),
        )
        response = self.act('schedule-deletion', target=user)
        self.assertEqual(response.status_code, http_status.HTTP_409_CONFLICT)

    def test_list(self):
        scheduled = DeletionRequestFactory(user=self.target)
        processing = DeletionRequestFactory(status='processing')
        DeletionRequestFactory(status='canceled')
        completed = self.completed()
        api = signed_in(self.support)

        def ids(**params):
            response = api.get(LIST_URL, params)
            self.assertEqual(response.status_code, http_status.HTTP_200_OK)
            return [entry['id'] for entry in response.data['results']]

        self.assertCountEqual(ids(), [scheduled.pk, processing.pk, completed.pk])
        self.assertEqual(
            ids(status='scheduled', ordering='requested_at'),
            [scheduled.pk, processing.pk],
        )
        self.assertEqual(ids(status='completed'), [completed.pk])
        self.assertEqual(ids(kind='organization'), [])
        entries = {entry['id']: entry for entry in api.get(LIST_URL).data['results']}
        self.assertEqual(entries[scheduled.pk]['subject_label'], self.target.full_name)
        self.assertEqual(entries[completed.pk]['subject_label'], '')

    def test_outsiders_are_refused(self):
        for api, status in (
            (signed_in(UserFactory()), http_status.HTTP_403_FORBIDDEN),
            (self.client, http_status.HTTP_401_UNAUTHORIZED),
        ):
            for url in (LIST_URL, reverse('platform:deletions-detail', args=[1])):
                with self.subTest(url=url, status=status):
                    self.assertEqual(api.get(url).status_code, status)

    def test_receipt_has_no_personal_data(self):
        user = UserFactory(first_name='Zoraide', last_name='Quintanilha')
        deletion = DeletionRequestFactory(user=user, due=True)
        MemberFactory(user=user)
        run_account_deletion(deletion.pk)
        response = signed_in(self.support).get(
            reverse('platform:deletions-detail', args=[deletion.pk])
        )
        self.assertEqual(response.status_code, http_status.HTTP_200_OK)
        self.assertEqual(response.data['subject_id'], user.pk)
        self.assertEqual(response.data['counts'], {'members': 1})
        self.assertIsNone(response.data['fiscal_profile'])
        self.assertEqual(response.data['invoices'], [])
        text = str(response.data).lower()
        for value in ('zoraide', 'quintanilha', user.email, user.username.lower()):
            self.assertNotIn(value, text)

    def test_receipt_only_when_completed(self):
        deletion = DeletionRequestFactory(user=self.target)
        response = self.api.get(
            reverse('platform:deletions-detail', args=[deletion.pk])
        )
        self.assertEqual(response.status_code, http_status.HTTP_404_NOT_FOUND)
