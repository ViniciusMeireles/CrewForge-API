from django.contrib.auth import get_user_model
from django.urls import reverse
from rest_framework import status as http_status
from rest_framework.test import APITestCase

from apps.accounts.factories.invitations import InvitationFactory
from apps.accounts.factories.users import DEFAULT_PASSWORD
from apps.audit.models.audit_event import AuditEvent
from apps.privacy.models import LegalAcceptance
from apps.privacy.tests.helpers import LegalDocumentsMixin, accepted

User = get_user_model()

USER = {
    'username': 'new-person',
    'first_name': 'New',
    'last_name': 'Person',
    'password': DEFAULT_PASSWORD,
}


class SignupAcceptanceTestCase(LegalDocumentsMixin, APITestCase):
    def setUp(self):
        self.invitation = InvitationFactory(email='invited@example.com')
        self.requests = {
            'owner': (
                reverse('accounts:signup-list'),
                {
                    'user': {**USER, 'email': 'owner@example.com'},
                    'organization': {'name': 'Acme', 'slug': 'acme'},
                },
            ),
            'invited': (
                reverse(
                    'accounts:members-create-with-invite', args=[self.invitation.key]
                ),
                {'user': USER},
            ),
        }

    def send(self, kind, documents=None):
        url, body = self.requests[kind]
        if documents is not None:
            body = {**body, 'accepted_documents': documents}
        return self.client.post(url, body, format='json')

    def test_refused_without_the_current_versions(self):
        self.publish(terms=['relevant', 'minor'], privacy=['relevant'])
        required = 'Accept the Terms of Use and the Privacy Policy to continue.'
        outdated = (
            'The documents were just updated. Read the new version and accept again.'
        )
        for kind in self.requests:
            for documents, message in (
                (None, required),
                ([], required),
                (accepted(terms=2, privacy=0), required),
                (accepted(), outdated),
            ):
                with self.subTest(kind=kind, documents=documents):
                    response = self.send(kind, documents)
                    self.assertEqual(
                        response.status_code, http_status.HTTP_400_BAD_REQUEST
                    )
                    self.assertEqual(
                        response.data['error']['details'],
                        {'accepted_documents': [message]},
                    )
                    self.assertFalse(
                        User.objects.filter(username='new-person').exists()
                    )

    def test_missing_acceptance_comes_with_the_other_errors(self):
        self.publish_both()
        url, _body = self.requests['owner']
        details = self.client.post(url, {}, format='json').data['error']['details']
        self.assertEqual(set(details), {'user', 'organization', 'accepted_documents'})

    def test_records_both_acceptances(self):
        self.publish_both()
        for kind in self.requests:
            with self.subTest(kind=kind):
                response = self.send(kind, accepted())
                self.assertEqual(
                    response.status_code, http_status.HTTP_201_CREATED, response.data
                )
                self.assertNotIn('accepted_documents', response.data)
                user = User.objects.get(username='new-person')
                self.assertEqual(user.legal_acceptances.count(), 2)
                self.assertEqual(user.accepted_terms_version, 1)
                self.assertEqual(
                    AuditEvent.objects.filter(
                        action='user.legal.accepted', subject_user=user
                    ).count(),
                    2,
                )
                User.objects.filter(pk=user.pk).update(username=f'was-{kind}')

    def test_optional_without_documents(self):
        for kind in self.requests:
            with self.subTest(kind=kind):
                response = self.send(kind)
                self.assertEqual(
                    response.status_code, http_status.HTTP_201_CREATED, response.data
                )
                User.objects.filter(username='new-person').update(
                    username=f'was-{kind}'
                )
        self.assertFalse(LegalAcceptance.objects.exists())
