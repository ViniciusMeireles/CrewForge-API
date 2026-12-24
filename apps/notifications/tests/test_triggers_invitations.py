from django.test import TestCase
from django.urls import reverse
from rest_framework import status as http_status
from rest_framework.test import APITestCase

from apps.accounts.choices import MemberRoleChoices
from apps.accounts.factories.invitations import InvitationFactory
from apps.accounts.factories.users import UserFactory
from apps.accounts.services.invitations import accept_invitation, decline_invitation
from apps.accounts.tests.mixins import APITestCaseMixin
from apps.notifications.factories import NotificationPreferenceFactory
from apps.notifications.models import Notification
from apps.notifications.tests.helpers import OrganizationSetupMixin, queued


def no_check(invitation):
    return None


class InvitationReceivedTestCase(OrganizationSetupMixin, APITestCaseMixin, APITestCase):
    def setUp(self):
        self.make_organization()
        self.client.force_authenticate(member=self.owner)

    def invite(self, email: str, role=MemberRoleChoices.MEMBER):
        with self.capture_emails():
            response = self.client.post(
                reverse('accounts:invitations-list'),
                {'email': email, 'role': role},
                format='json',
            )
        self.assertEqual(response.status_code, http_status.HTTP_201_CREATED)
        return response

    def test_received_for_verified_user(self):
        user = UserFactory(email='Maria@Example.com')
        self.invite('maria@example.com', MemberRoleChoices.MANAGER)
        notification = Notification.objects.get(user=user)
        self.assertEqual(notification.type, 'invitation.received')
        self.assertIsNone(notification.organization)
        self.assertEqual(
            notification.params, {'organization': 'Acme Inc', 'role': 'manager'}
        )

    def test_received_skips_unverified_unknown_and_inactive(self):
        UserFactory(email='unverified@example.com', email_verified_at=None)
        UserFactory(email='inactive@example.com', is_active=False)
        for email in (
            'unverified@example.com',
            'inactive@example.com',
            'nobody@example.com',
        ):
            self.invite(email)
        self.assertFalse(Notification.objects.exists())

    def test_sender_is_stored(self):
        response = self.invite('someone@example.com')
        from apps.accounts.models.invitation import Invitation

        invitation = Invitation.objects.get(pk=response.data['id'])
        self.assertEqual(invitation.created_by, self.owner.user)


class InvitationAnsweredTestCase(OrganizationSetupMixin, TestCase):
    def setUp(self):
        self.make_organization()
        self.invited = UserFactory()

    def invitation(self, role, sender=None):
        return InvitationFactory(
            organization=self.organization,
            email=self.invited.email,
            role=role,
            created_by=sender,
        )

    def answer(self, invitation, accepted=True):
        with self.capture_emails() as apply_async:
            if accepted:
                accept_invitation(
                    invitation_pk=invitation.pk, user=self.invited, check=no_check
                )
            else:
                decline_invitation(
                    invitation_pk=invitation.pk, user=self.invited, check=no_check
                )
        return apply_async

    def recipients(self, key):
        return set(
            Notification.objects.filter(type=key).values_list('user_id', flat=True)
        )

    def test_accepted_member_role_notifies_sender_owner_and_admins(self):
        apply_async = self.answer(
            self.invitation(MemberRoleChoices.MEMBER, sender=self.manager.user)
        )
        self.assertEqual(
            self.recipients('invitation.accepted'),
            {self.manager.user_id, self.owner.user_id, self.admin.user_id},
        )
        notification = Notification.objects.filter(type='invitation.accepted').first()
        self.assertEqual(notification.organization, self.organization)
        self.assertEqual(
            notification.params, {'email': self.invited.email, 'role': 'member'}
        )
        emails = queued(apply_async)
        self.assertEqual({name for name, _, _ in emails}, {'InvitationAnsweredEmail'})
        self.assertEqual(len(emails), 3)
        self.assertTrue(all(kwargs['accepted'] for _, _, kwargs in emails))

    def test_declined_admin_role_notifies_owner_and_sender_only(self):
        self.answer(
            self.invitation(MemberRoleChoices.ADMIN, sender=self.admin.user),
            accepted=False,
        )
        self.assertEqual(
            self.recipients('invitation.declined'),
            {self.owner.user_id, self.admin.user_id},
        )

    def test_owner_sender_is_notified_once_and_answerer_never(self):
        self.answer(self.invitation(MemberRoleChoices.ADMIN, sender=self.owner.user))
        self.assertEqual(
            list(
                Notification.objects.filter(type='invitation.accepted').values_list(
                    'user_id', flat=True
                )
            ),
            [self.owner.user_id],
        )
        self.assertFalse(Notification.objects.filter(user=self.invited).exists())

    def test_legacy_invitation_without_sender(self):
        self.answer(self.invitation(MemberRoleChoices.MANAGER))
        self.assertEqual(
            self.recipients('invitation.accepted'),
            {self.owner.user_id, self.admin.user_id},
        )

    def test_email_respects_the_shared_preference(self):
        NotificationPreferenceFactory(user=self.owner.user, type='invitation.answered')
        apply_async = self.answer(self.invitation(MemberRoleChoices.ADMIN))
        self.assertEqual(queued(apply_async), [])
        self.assertEqual(self.recipients('invitation.accepted'), {self.owner.user_id})
