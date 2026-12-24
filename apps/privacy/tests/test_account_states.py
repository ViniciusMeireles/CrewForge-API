from types import SimpleNamespace

from django.test import SimpleTestCase
from django.urls import URLResolver, get_resolver, reverse
from rest_framework import status as http_status
from rest_framework.permissions import AllowAny
from rest_framework.test import APITestCase

from apps.accounts.choices import MemberRoleChoices
from apps.accounts.exceptions import LegalAcceptanceRequired
from apps.accounts.factories.members import MemberFactory
from apps.accounts.factories.users import DEFAULT_PASSWORD, UserFactory
from apps.platform.authentication import ImpersonationAuthentication
from apps.platform.tests.test_impersonation import signed_in
from apps.privacy.account_states import (
    ALLOWED_WHILE_PENDING,
    refuse_pending_acceptance,
)
from apps.privacy.tests.helpers import LegalDocumentsMixin, accepted

OWN_AUTHENTICATION = {
    'accounts:token_obtain_pair',
    'accounts:token_refresh',
    'accounts:token_verify',
    'billing:webhook-asaas',
    'privacy:legal-document',
    'privacy:legal-documents',
    'redoc',
    'schema',
    'swagger-ui',
}
CODE = 'LEGAL_ACCEPTANCE_REQUIRED'


def api_routes(patterns=None, namespace=None, prefix=''):
    for pattern in patterns if patterns is not None else get_resolver().url_patterns:
        route = prefix + str(pattern.pattern)
        if isinstance(pattern, URLResolver):
            yield from api_routes(
                pattern.url_patterns, pattern.namespace or namespace, route
            )
            continue
        view = getattr(pattern.callback, 'cls', None)
        if view is not None and route.startswith('api/'):
            name = f'{namespace}:{pattern.name}' if namespace else pattern.name
            yield name, view


class RouteCoverageTestCase(LegalDocumentsMixin, SimpleTestCase):
    def test_every_route_checks_the_state(self):
        outside = {
            name
            for name, view in api_routes()
            if view.authentication_classes != [ImpersonationAuthentication]
        }
        self.assertEqual(outside, OWN_AUTHENTICATION)

    def test_every_other_route_is_refused(self):
        self.publish_both()
        user = UserFactory.build()
        names = {name for name, _view in api_routes()}
        self.assertLessEqual(ALLOWED_WHILE_PENDING, names)
        allowed = set()
        for name in names:
            request = SimpleNamespace(resolver_match=SimpleNamespace(view_name=name))
            try:
                refuse_pending_acceptance(request, user)
            except LegalAcceptanceRequired:
                continue
            allowed.add(name)
        self.assertEqual(allowed, ALLOWED_WHILE_PENDING)

    def test_request_without_a_route_is_refused(self):
        self.publish_both()
        with self.assertRaises(LegalAcceptanceRequired):
            refuse_pending_acceptance(SimpleNamespace(), UserFactory.build())

    def test_public_routes_are_allowed(self):
        public = {
            name for name, view in api_routes() if AllowAny in view.permission_classes
        }
        self.assertLessEqual(public - OWN_AUTHENTICATION, ALLOWED_WHILE_PENDING)


class PendingAcceptanceTestCase(LegalDocumentsMixin, APITestCase):
    def setUp(self):
        self.member = MemberFactory(role=MemberRoleChoices.ADMIN)
        self.user = self.member.user
        self.api = signed_in(self.user)

    def assert_refused(self, response):
        self.assertEqual(response.status_code, http_status.HTTP_403_FORBIDDEN)
        self.assertEqual(response.data['error']['code'], CODE)

    def test_nobody_is_pending_without_documents(self):
        response = self.api.get(reverse('accounts:organizations-list'))
        self.assertEqual(response.status_code, http_status.HTTP_200_OK)
        session = self.api.get(reverse('accounts:session'))
        self.assertEqual(session.data['pending_documents'], [])

    def test_works_after_accepting(self):
        login = reverse(
            'accounts:organizations-login', args=[self.member.organization_id]
        )
        self.publish_both()
        self.assert_refused(self.api.post(login))
        self.assert_refused(self.api.get(reverse('accounts:users-me')))
        session = self.api.get(reverse('accounts:session'))
        self.assertEqual(session.status_code, http_status.HTTP_200_OK)
        self.assertEqual(
            [entry['document'] for entry in session.data['pending_documents']],
            ['terms', 'privacy'],
        )

        response = self.api.post(
            reverse('privacy:legal-acceptances'),
            {'accepted_documents': accepted()},
            format='json',
        )

        self.assertEqual(response.status_code, http_status.HTTP_200_OK)
        response = self.api.post(login)
        self.assertEqual(response.status_code, http_status.HTTP_200_OK)
        self.assertEqual(response.data['pending_documents'], [])

    def test_minor_version_does_not_block(self):
        self.publish(terms=['relevant', 'minor'])
        self.user.accepted_terms_version = 1
        self.user.save()
        response = self.api.get(reverse('accounts:users-me'))
        self.assertEqual(response.status_code, http_status.HTTP_200_OK)

    def test_open_organization_is_refused(self):
        self.api.post(
            reverse('accounts:organizations-login', args=[self.member.organization_id])
        )
        self.publish_both()
        for name in ('accounts:members-list', 'teams:teams-list'):
            with self.subTest(name=name):
                self.assert_refused(self.api.get(reverse(name)))

    def test_sign_in_and_sign_out_stay_available(self):
        self.publish_both()
        response = self.api.post(
            reverse('accounts:token_obtain_pair'),
            {'username': self.user.username, 'password': DEFAULT_PASSWORD},
            format='json',
        )
        self.assertEqual(response.status_code, http_status.HTTP_200_OK)
        response = self.api.post(
            reverse('accounts:logout'),
            {'refresh': self.api.refresh_token},
            format='json',
        )
        self.assertLess(response.status_code, http_status.HTTP_300_MULTIPLE_CHOICES)


class ImpersonationAcceptanceTestCase(LegalDocumentsMixin, APITestCase):
    def setUp(self):
        self.publish_both()
        self.staff = UserFactory(
            platform_role='support',
            accepted_terms_version=1,
            accepted_privacy_version=1,
        )
        self.target = MemberFactory().user
        self.api = signed_in(self.staff)

    def start(self):
        return self.api.post(
            reverse('platform:users-impersonate', args=[self.target.pk]),
            {'reason': 'Checking a reported problem.'},
            format='json',
        )

    def test_pending_target_can_be_viewed_but_not_accept(self):
        started = self.start()
        self.assertEqual(started.status_code, http_status.HTTP_200_OK)
        self.assertEqual(started.data['pending_documents'], [])
        session = self.api.get(reverse('accounts:session')).data
        self.assertEqual(session['user']['id'], self.target.pk)
        self.assertEqual(session['pending_documents'], [])
        response = self.api.get(reverse('accounts:users-me'))
        self.assertEqual(response.status_code, http_status.HTTP_200_OK)

        response = self.api.post(
            reverse('privacy:legal-acceptances'),
            {'accepted_documents': accepted()},
            format='json',
        )

        self.assertEqual(response.status_code, http_status.HTTP_403_FORBIDDEN)
        self.assertEqual(response.data['error']['code'], 'READ_ONLY_IMPERSONATION')
        self.assertFalse(self.target.legal_acceptances.exists())

    def test_pending_staff_is_refused_and_can_leave(self):
        self.start()
        self.staff.accepted_terms_version = 0
        self.staff.save()
        response = self.api.get(reverse('accounts:users-me'))
        self.assertEqual(response.data['error']['code'], CODE)
        session = self.api.get(reverse('accounts:session')).data
        self.assertEqual(session['pending_documents'], [])
        response = self.api.post(reverse('platform:impersonation-exit'))
        self.assertLess(response.status_code, http_status.HTTP_300_MULTIPLE_CHOICES)
        session = self.api.get(reverse('accounts:session')).data
        self.assertEqual(session['pending_documents'][0]['document'], 'terms')
        response = self.api.get(reverse('platform:overview'))
        self.assertEqual(response.data['error']['code'], CODE)
