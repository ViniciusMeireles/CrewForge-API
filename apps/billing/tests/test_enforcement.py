from django.db import connection
from django.test import SimpleTestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import URLResolver, get_resolver, reverse
from rest_framework import status as http_status

from apps.accounts.choices import MemberRoleChoices, OrganizationStatusChoices
from apps.accounts.factories.invitations import InvitationFactory
from apps.accounts.factories.members import MemberFactory
from apps.accounts.factories.organizations import OrganizationFactory
from apps.accounts.factories.users import UserFactory
from apps.accounts.mixins.requests import OrganizationScopedRequestMixin
from apps.accounts.models.organization import Organization
from apps.accounts.tests.permission_matrix import (
    ADMIN,
    ANONYMOUS,
    INACTIVE,
    MANAGER,
    MEMBER,
    OTHER_ORGANIZATION,
    OWNER,
    Action,
    PermissionMatrixMixin,
)
from apps.billing import payments
from apps.billing.models.invoice import Invoice
from apps.billing.models.subscription import Subscription
from apps.billing.tests.helpers import make_delinquent
from apps.billing.tests.test_payment_views import BillingTestCase
from apps.teams.factories.teams import TeamFactory

OUTSIDE_THE_ORGANIZATION = {
    'APIRootView',
    'AccountDeletionCancelView',
    'AccountDeletionView',
    'DataExportFileView',
    'PlatformDeletionViewSet',
    'UserExportView',
    'ApiDocsView',
    'AsaasWebhookView',
    'EmailVerificationConfirmView',
    'EmailVerificationResendView',
    'ImpersonationExitView',
    'LegalAcceptanceView',
    'LegalDocumentListView',
    'LegalDocumentView',
    'LogoutView',
    'NotificationPreferencesViewSet',
    'PasswordResetConfirmView',
    'PasswordResetRequestView',
    'PlanListView',
    'PlatformAuditEventViewSet',
    'PlatformOrganizationViewSet',
    'PlatformOverviewView',
    'PlatformPlanViewSet',
    'PlatformUserViewSet',
    'SignupViewSet',
    'SpectacularAPIView',
    'SpectacularRedocView',
    'TokenObtainPairView',
    'TokenRefreshView',
    'TokenVerifyView',
    'UserProfileViewSet',
    'session_config',
}
BILLING_EXEMPT = {
    'BillingProfileView',
    'InvoiceListView',
    'NotificationViewSet',
    'SubscriptionCancelView',
    'SubscriptionChangeView',
    'SubscriptionDiscardChangeView',
    'SubscriptionPreviewView',
    'SubscriptionResumeView',
    'SubscriptionView',
}


def api_view_classes(patterns=None, prefix=''):
    for pattern in patterns if patterns is not None else get_resolver().url_patterns:
        route = prefix + str(pattern.pattern)
        if isinstance(pattern, URLResolver):
            yield from api_view_classes(pattern.url_patterns, route)
            continue
        view = getattr(pattern.callback, 'cls', None)
        if view is not None and route.startswith('api/'):
            yield view


class CoverageTestCase(SimpleTestCase):
    def test_every_organization_view_is_enforced(self):
        outside = {
            view.__name__
            for view in api_view_classes()
            if not issubclass(view, OrganizationScopedRequestMixin)
        }
        self.assertEqual(outside - OUTSIDE_THE_ORGANIZATION, set())

    def test_only_billing_opts_out(self):
        exempt = {
            view.__name__
            for view in api_view_classes()
            if getattr(view, 'billing_state_exempt', False)
        }
        self.assertEqual(exempt, BILLING_EXEMPT)


def _team_url(case):
    team = TeamFactory(organization=case.organization)
    return reverse('teams:teams-detail', args=[team.pk])


ACTIONS = {
    'team_list': Action('get', lambda case: reverse('teams:teams-list')),
    'team_create': Action(
        'post',
        lambda case: reverse('teams:teams-list'),
        lambda case: {'name': 'New', 'slug': 'new'},
    ),
    'team_delete': Action('delete', _team_url),
    'member_list': Action('get', lambda case: reverse('accounts:members-list')),
    'billing_read': Action('get', lambda case: reverse('billing:subscription')),
    'invoices': Action('get', lambda case: reverse('billing:invoices')),
    'billing_cancel': Action(
        'post', lambda case: reverse('billing:subscription-cancel')
    ),
    'session': Action('get', lambda case: reverse('accounts:session')),
}


class DelinquentMatrixMixin(PermissionMatrixMixin):
    actions = ACTIONS
    status = ''

    def setUp(self):
        super().setUp()
        make_delinquent(self.organization, self.status)


@override_settings(BILLING_DELINQUENCY_ENABLED=True)
class RestrictedMatrixTestCase(DelinquentMatrixMixin, BillingTestCase):
    status = 'restricted'
    matrix = {
        ANONYMOUS: dict.fromkeys(ACTIONS, 401),
        OWNER: {
            **dict.fromkeys(ACTIONS, 200),
            'team_create': 403,
            'team_delete': 403,
        },
        ADMIN: {
            **dict.fromkeys(ACTIONS, 200),
            'team_create': 403,
            'team_delete': 403,
            'billing_cancel': 403,
        },
        **{
            role: {
                **dict.fromkeys(ACTIONS, 403),
                'team_list': 200,
                'member_list': 200,
                'session': 200,
            }
            for role in (MANAGER, MEMBER)
        },
        INACTIVE: {**dict.fromkeys(ACTIONS, 403), 'session': 200},
        OTHER_ORGANIZATION: {'team_create': 201, 'team_list': 200},
    }


@override_settings(BILLING_DELINQUENCY_ENABLED=True)
class SuspendedMatrixTestCase(DelinquentMatrixMixin, BillingTestCase):
    status = 'suspended'
    matrix = {
        ANONYMOUS: dict.fromkeys(ACTIONS, 401),
        OWNER: {
            **dict.fromkeys(ACTIONS, 403),
            'billing_read': 200,
            'invoices': 200,
            'billing_cancel': 200,
            'session': 200,
        },
        **{
            role: {**dict.fromkeys(ACTIONS, 403), 'session': 200}
            for role in (ADMIN, MANAGER, MEMBER, INACTIVE)
        },
        OTHER_ORGANIZATION: {'team_create': 201, 'team_list': 200},
    }


@override_settings(BILLING_DELINQUENCY_ENABLED=True)
class EnforcementTestCase(BillingTestCase):
    teams_url = reverse('teams:teams-list')
    session_url = reverse('accounts:session')

    def create_team(self):
        return self.client.post(
            self.teams_url, {'name': 'New', 'slug': 'new'}, format='json'
        )

    def login(self):
        return self.client.post(
            reverse('accounts:organizations-login', args=[self.organization.pk]),
            format='json',
        )

    def card(self):
        response = self.client.get(reverse('accounts:organizations-list'))
        return next(
            item
            for item in response.data['results']
            if item['id'] == self.organization.pk
        )

    def test_restricted_refuses_writes_without_billing_data(self):
        make_delinquent(self.organization, 'restricted')
        for role in (
            MemberRoleChoices.ADMIN,
            MemberRoleChoices.MANAGER,
            MemberRoleChoices.MEMBER,
        ):
            with self.subTest(role=role):
                self.as_role(role)
                with self.assertLogs('apps.accounts.mixins.requests', level='INFO'):
                    response = self.create_team()
                error = response.data['error']
                self.assertEqual(response.status_code, http_status.HTTP_403_FORBIDDEN)
                self.assertEqual(error['code'], 'BILLING_RESTRICTED')
                self.assertFalse(error.get('details'))
                self.assertEqual(
                    self.client.get(self.teams_url).status_code, http_status.HTTP_200_OK
                )

    def test_past_due_keeps_full_access(self):
        make_delinquent(self.organization, 'past_due')
        self.assertEqual(self.create_team().status_code, http_status.HTTP_201_CREATED)
        self.assertFalse(self.client.get(self.session_url).data['read_only'])

    def test_payment_restores_writes(self):
        make_delinquent(self.organization, 'restricted')
        invoice = Invoice.objects.get()
        self.fake_gateway.set_status(invoice.gateway_id, 'paid')
        payments.sync_invoice(invoice.gateway_id)
        self.assertEqual(self.create_team().status_code, http_status.HTTP_201_CREATED)

    def test_suspended_member_is_dropped_once(self):
        make_delinquent(self.organization, 'suspended')
        self.as_role(MemberRoleChoices.ADMIN)
        response = self.client.get(self.teams_url)
        self.assertEqual(response.data['error']['code'], 'BILLING_SUSPENDED')
        self.assertFalse(response.data['error'].get('details'))
        self.assertNotIn('organization_id', self.client.session)

    def test_suspended_owner_keeps_the_context(self):
        make_delinquent(self.organization, 'suspended')
        response = self.client.get(self.teams_url)
        self.assertEqual(response.data['error']['code'], 'BILLING_SUSPENDED')
        self.assertIn('organization_id', self.client.session)
        data = self.client.get(self.session_url).data
        allowed = {key for key, value in data['member']['access'].items() if value}
        self.assertEqual(allowed, {'billing', 'billing_manage', 'ownership'})
        self.assertEqual(data['subscription']['status'], 'suspended')
        self.assertEqual(
            data['subscription']['delinquency']['payment_url'],
            Invoice.objects.get().payment_url,
        )

    def test_session_drops_the_member_silently(self):
        make_delinquent(self.organization, 'suspended')
        self.as_role(MemberRoleChoices.MANAGER)
        response = self.client.get(self.session_url)
        self.assertEqual(response.status_code, http_status.HTTP_200_OK)
        self.assertIsNone(response.data['organization'])
        self.assertIsNone(response.data['member'])
        self.assertNotIn('organization_id', self.client.session)

    def test_login(self):
        make_delinquent(self.organization, 'suspended')
        self.assertEqual(self.login().status_code, http_status.HTTP_200_OK)
        self.as_role(MemberRoleChoices.ADMIN)
        response = self.login()
        self.assertEqual(response.status_code, http_status.HTTP_403_FORBIDDEN)
        self.assertEqual(response.data['error']['code'], 'BILLING_SUSPENDED')

    def test_manual_suspension_prevails(self):
        make_delinquent(self.organization, 'suspended')
        Organization.objects.filter(pk=self.organization.pk).update(
            status=OrganizationStatusChoices.SUSPENDED
        )
        self.assertEqual(self.login().data['error']['code'], 'ORGANIZATION_SUSPENDED')
        self.assertEqual(
            (self.card()['billing_suspended'], self.card()['can_enter']), (True, False)
        )
        invoice = Invoice.objects.get()
        self.fake_gateway.set_status(invoice.gateway_id, 'paid')
        payments.sync_invoice(invoice.gateway_id)
        self.assertEqual(self.subscription.status, 'active')
        self.assertEqual(self.login().data['error']['code'], 'ORGANIZATION_SUSPENDED')

    def test_cards(self):
        self.assertEqual(
            (self.card()['billing_suspended'], self.card()['can_enter']), (False, True)
        )
        make_delinquent(self.organization, 'suspended')
        for role, can_enter in (
            (MemberRoleChoices.OWNER, True),
            (MemberRoleChoices.ADMIN, False),
            (MemberRoleChoices.MEMBER, False),
        ):
            with self.subTest(role=role):
                self.as_role(role)
                card = self.card()
                self.assertTrue(card['billing_suspended'])
                self.assertEqual(card['can_enter'], can_enter)
                session = self.client.get(self.session_url).data
                self.assertEqual(session['organizations'][0]['can_enter'], can_enter)

    def test_read_only_notice_by_role(self):
        make_delinquent(self.organization, 'restricted')
        for role, sees_billing in (
            (MemberRoleChoices.OWNER, True),
            (MemberRoleChoices.ADMIN, True),
            (MemberRoleChoices.MANAGER, False),
            (MemberRoleChoices.MEMBER, False),
        ):
            with self.subTest(role=role):
                self.as_role(role)
                data = self.client.get(self.session_url).data
                self.assertTrue(data['read_only'])
                self.assertEqual(data['subscription'] is not None, sees_billing)
                if sees_billing:
                    url = data['subscription']['delinquency']['payment_url']
                    self.assertEqual(url is not None, role == MemberRoleChoices.OWNER)

    def test_another_organization_is_unaffected(self):
        other = OrganizationFactory()
        member = MemberFactory(
            organization=other, user=self.organization.owner.user, role='admin'
        )
        make_delinquent(self.organization, 'suspended')
        self.client.force_authenticate(member=member)
        self.assertEqual(self.create_team().status_code, http_status.HTTP_201_CREATED)

    def test_invitations_are_refused_but_can_be_declined(self):
        for status in ('restricted', 'suspended'):
            with self.subTest(status=status):
                make_delinquent(self.organization, status)
                user = UserFactory()
                invitation = InvitationFactory(
                    organization=self.organization, email=user.email
                )
                self.client.force_authenticate(user=user)
                kwargs = {'invitation_pk': invitation.pk}
                response = self.client.post(
                    reverse('accounts:invitations-accept', kwargs=kwargs)
                )
                self.assertEqual(response.status_code, http_status.HTTP_409_CONFLICT)
                self.assertEqual(
                    response.data['error']['message'],
                    "This organization isn't accepting new members right now.",
                )
                response = self.client.post(
                    reverse('accounts:invitations-decline', kwargs=kwargs)
                )
                self.assertEqual(response.status_code, http_status.HTTP_200_OK)
                payments.cancel(self.organization)

    def test_sign_up_by_invitation_is_refused(self):
        make_delinquent(self.organization, 'restricted')
        invitation = InvitationFactory(organization=self.organization)
        self.client.logout()
        response = self.client.post(
            reverse(
                'accounts:members-create-with-invite',
                kwargs={'invitation_key': invitation.key},
            ),
            {},
            format='json',
        )
        self.assertEqual(response.status_code, http_status.HTTP_409_CONFLICT)

    def test_user_level_actions_stay_open(self):
        make_delinquent(self.organization, 'restricted')
        response = self.client.post(
            reverse('accounts:organizations-list'),
            {'name': 'Second', 'slug': 'second'},
            format='json',
        )
        self.assertEqual(response.status_code, http_status.HTTP_201_CREATED)

    def test_the_switch_off_lifts_everything(self):
        make_delinquent(self.organization, 'suspended')
        with override_settings(BILLING_DELINQUENCY_ENABLED=False):
            self.as_role(MemberRoleChoices.MANAGER)
            self.assertEqual(
                self.create_team().status_code, http_status.HTTP_201_CREATED
            )
            data = self.client.get(self.session_url).data
            self.assertFalse(data['read_only'])
            self.assertTrue(data['organizations'][0]['can_enter'])

    def count(self, url):
        with CaptureQueriesContext(connection) as queries:
            self.assertEqual(self.client.get(url).status_code, http_status.HTTP_200_OK)
        return len(queries)

    def test_query_counts(self):
        with override_settings(BILLING_DELINQUENCY_ENABLED=False):
            off = self.count(self.session_url)
            teams_off = self.count(self.teams_url)
        self.assertEqual(self.count(self.session_url), off)
        self.assertEqual(self.count(self.teams_url), teams_off)
        make_delinquent(self.organization, 'restricted')
        self.assertLessEqual(self.count(self.session_url), off + 2)
        self.assertEqual(self.count(self.teams_url), teams_off)

    def test_organization_list_queries_do_not_grow(self):
        url = reverse('accounts:organizations-list')
        before = self.count(url)
        for _ in range(3):
            MemberFactory(
                organization=OrganizationFactory(), user=self.organization.owner.user
            )
        self.assertEqual(self.count(url), before)

    def test_platform_detail_has_no_payment_url(self):
        from apps.platform.serializers import PlatformSubscriptionDetailSerializer

        make_delinquent(self.organization, 'restricted')
        data = PlatformSubscriptionDetailSerializer(self.subscription).data
        self.assertEqual(data['delinquency']['next_status'], 'suspended')
        self.assertIsNone(data['delinquency']['payment_url'])
        Subscription.objects.filter(pk=self.subscription.pk).update(
            status='active', delinquent_since=None
        )
        data = PlatformSubscriptionDetailSerializer(self.subscription).data
        self.assertIsNone(data['delinquency'])
