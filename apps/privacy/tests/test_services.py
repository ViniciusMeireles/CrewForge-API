from concurrent.futures import ThreadPoolExecutor

from django.db import connection
from django.test import RequestFactory, TestCase, TransactionTestCase
from django.utils import translation

from apps.accounts.factories.users import UserFactory
from apps.audit.models.audit_event import AuditEvent
from apps.privacy.factories import LegalAcceptanceFactory
from apps.privacy.models import LegalAcceptance
from apps.privacy.services import accept_documents, pending_documents
from apps.privacy.tests.helpers import LegalDocumentsMixin

BOTH = (('terms', 1), ('privacy', 1))


class PendingDocumentsTestCase(LegalDocumentsMixin, TestCase):
    def pending(self, terms=0, privacy=0):
        user = UserFactory.build(
            accepted_terms_version=terms, accepted_privacy_version=privacy
        )
        with self.assertNumQueries(0):
            return [
                (entry.document, entry.version) for entry in pending_documents(user)
            ]

    def test_nothing_published(self):
        self.assertEqual(self.pending(), [])

    def test_relevant_minor_and_mixed(self):
        self.publish(
            terms=['relevant', 'relevant', 'minor'], privacy=['relevant', 'minor']
        )
        self.assertEqual(self.pending(), [('terms', 3), ('privacy', 2)])
        self.assertEqual(self.pending(terms=1, privacy=1), [('terms', 3)])
        self.assertEqual(self.pending(terms=2, privacy=1), [])
        self.assertEqual(self.pending(terms=3, privacy=2), [])


class AcceptDocumentsTestCase(LegalDocumentsMixin, TestCase):
    def setUp(self):
        self.publish_both()
        self.user = UserFactory()
        self.request = RequestFactory().post('/', REMOTE_ADDR='10.1.2.3')

    def accept(self, accepted=BOTH):
        accept_documents(user=self.user, accepted=accepted, request=self.request)

    def test_stores_version_language_and_ip(self):
        with translation.override('pt-br'):
            self.accept()
        acceptance = self.user.legal_acceptances.get(document='terms')
        self.assertEqual(
            (acceptance.version, acceptance.language, acceptance.ip),
            (1, 'pt-br', '10.1.2.3'),
        )
        self.assertEqual(self.user.accepted_terms_version, 1)
        self.user.refresh_from_db()
        self.assertEqual(self.user.accepted_terms_version, 1)
        self.assertEqual(self.user.accepted_privacy_version, 1)
        self.assertEqual(pending_documents(self.user), [])

    def test_repeated_acceptance_changes_nothing(self):
        self.accept()
        before = list(LegalAcceptance.objects.values())
        self.accept()
        self.assertEqual(list(LegalAcceptance.objects.values()), before)
        self.assertEqual(self.events().count(), 2)

    def events(self):
        return AuditEvent.objects.filter(action='user.legal.accepted')

    def test_one_event_per_new_acceptance(self):
        self.accept()
        event = self.events().get(metadata__document='terms')
        self.assertEqual(event.metadata, {'document': 'terms', 'version': 1})
        self.assertEqual(event.subject_user, self.user)
        self.assertEqual(event.actor_user, self.user)
        self.assertIsNone(event.organization)

    def test_record_is_immutable(self):
        acceptance = LegalAcceptanceFactory()
        with self.assertRaises(RuntimeError):
            acceptance.save()
        with self.assertRaises(RuntimeError):
            acceptance.delete()


class ConcurrentAcceptanceTestCase(LegalDocumentsMixin, TransactionTestCase):
    def test_simultaneous_acceptances(self):
        self.publish_both()
        user = UserFactory()

        def accept(_index):
            try:
                accept_documents(user=user, accepted=BOTH, request=None)
            finally:
                connection.close()

        with ThreadPoolExecutor(4) as pool:
            list(pool.map(accept, range(4)))
        self.assertEqual(LegalAcceptance.objects.count(), 2)
        self.assertEqual(
            AuditEvent.objects.filter(action='user.legal.accepted').count(), 2
        )
