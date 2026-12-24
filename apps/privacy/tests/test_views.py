from django.urls import reverse
from rest_framework import status as http_status
from rest_framework.test import APITestCase

from apps.accounts.factories.users import UserFactory
from apps.privacy.factories import LegalAcceptanceFactory
from apps.privacy.tests.helpers import LegalDocumentsMixin, accepted


class LegalDocumentViewsTestCase(LegalDocumentsMixin, APITestCase):
    def test_list(self):
        url = reverse('privacy:legal-documents')
        self.assertEqual(self.client.get(url).data, [])
        self.publish(terms=['relevant', 'minor'], privacy=['relevant'])
        response = self.client.get(url, HTTP_ACCEPT_LANGUAGE='pt-BR')
        self.assertEqual(response.status_code, http_status.HTTP_200_OK)
        self.assertEqual(
            dict(response.data[0]),
            {
                'document': 'terms',
                'version': 2,
                'kind': 'minor',
                'published_on': '2026-01-15',
                'summary': 'Mudança 2',
            },
        )
        self.assertEqual(len(response.data), 2)

    def test_retrieve_language(self):
        self.publish(terms=['relevant'])
        url = reverse('privacy:legal-document', args=['terms'])
        response = self.client.get(url)
        self.assertEqual(response.status_code, http_status.HTTP_200_OK)
        self.assertEqual(response.data['title'], 'Terms of Use')
        self.assertEqual(response.data['language'], 'en')
        self.assertEqual(
            response.json()['sections'],
            [
                {
                    'id': 'rules',
                    'title': 'Rules',
                    'blocks': [{'type': 'paragraph', 'items': ['Text.']}],
                }
            ],
        )
        for kwargs in (
            {'data': {'language': 'pt-br'}},
            {'HTTP_ACCEPT_LANGUAGE': 'pt-BR'},
        ):
            with self.subTest(kwargs=kwargs):
                response = self.client.get(url, **kwargs)
                self.assertEqual(response.data['title'], 'Termos de Uso')
                self.assertEqual(response.data['language'], 'pt-br')
                self.assertEqual(response.data['summary'], 'Mudança 1')

    def test_retrieve_errors(self):
        self.publish(terms=['relevant'])
        for document in ('privacy', 'cookies'):
            response = self.client.get(
                reverse('privacy:legal-document', args=[document])
            )
            self.assertEqual(response.status_code, http_status.HTTP_404_NOT_FOUND)
        response = self.client.get(
            reverse('privacy:legal-document', args=['terms']), {'language': 'fr'}
        )
        self.assertEqual(response.status_code, http_status.HTTP_400_BAD_REQUEST)

    def test_invalid_token_does_not_block_the_documents(self):
        self.publish(terms=['relevant'])
        self.client.credentials(HTTP_AUTHORIZATION='Bearer invalid')
        response = self.client.get(reverse('privacy:legal-document', args=['terms']))
        self.assertEqual(response.status_code, http_status.HTTP_200_OK)


class LegalAcceptanceViewTestCase(LegalDocumentsMixin, APITestCase):
    url = '/api/accounts/users/me/legal-acceptances/'

    def setUp(self):
        self.user = UserFactory()
        self.client.force_authenticate(user=self.user)

    def post(self, documents):
        return self.client.post(
            self.url, {'accepted_documents': documents}, format='json'
        )

    def test_anonymous(self):
        self.client.force_authenticate(user=None)
        for response in (self.client.get(self.url), self.post([])):
            self.assertEqual(response.status_code, http_status.HTTP_401_UNAUTHORIZED)

    def test_history_is_own_and_without_ip(self):
        LegalAcceptanceFactory(user=self.user)
        LegalAcceptanceFactory()
        response = self.client.get(self.url)
        self.assertEqual(len(response.data), 1)
        self.assertEqual(
            set(response.data[0]), {'document', 'version', 'accepted_at', 'language'}
        )

    def test_accept_returns_the_history(self):
        self.publish_both()
        response = self.post(accepted())
        self.assertEqual(response.status_code, http_status.HTTP_200_OK)
        self.assertEqual(
            {row['document'] for row in response.data}, {'terms', 'privacy'}
        )

    def test_partial_acceptance(self):
        self.publish_both()
        response = self.post(accepted(privacy=0))
        self.assertEqual(response.status_code, http_status.HTTP_400_BAD_REQUEST)
        self.assertIn('accepted_documents', response.data['error']['details'])
        self.assertFalse(self.user.legal_acceptances.exists())

    def test_outdated_or_unpublished_version(self):
        self.publish(terms=['relevant', 'relevant'])
        for documents in (accepted(privacy=0), accepted(terms=2), accepted(terms=9)):
            with self.subTest(documents=documents):
                response = self.post(documents)
                self.assertEqual(response.status_code, http_status.HTTP_409_CONFLICT)
                self.assertEqual(response.data['error']['code'], 'INVALID_STATE')
                self.assertEqual(
                    response.data['error']['details'], {'reason': 'document_outdated'}
                )

    def test_malformed(self):
        for body in ({}, {'accepted_documents': [{'document': 'x', 'version': 1}]}):
            response = self.client.post(self.url, body, format='json')
            self.assertEqual(response.status_code, http_status.HTTP_400_BAD_REQUEST)
