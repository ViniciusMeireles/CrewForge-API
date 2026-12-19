from django.urls import reverse
from rest_framework import status as http_status
from rest_framework.test import APITestCase

from apps.accounts.factories.organizations import OrganizationFactory
from apps.accounts.factories.users import UserFactory
from apps.accounts.tests.mixins import APITestCaseMixin
from apps.audit.choices import AuditActionChoices, AuditActorTypeChoices
from apps.audit.models.audit_event import AuditEvent
from apps.billing.factories.plans import PlanFactory
from apps.billing.models.plan import Plan
from apps.billing.models.subscription import Subscription
from apps.platform.tests.mixins import PlatformTestMixin

LIMITS = {
    'max_members': 50,
    'max_teams': None,
    'storage_mb': 10240,
    'audit': True,
    'audit_retention_days': 365,
}


class PlansTestCase(PlatformTestMixin, APITestCaseMixin, APITestCase):
    list_url = reverse('platform:plans-list')

    def setUp(self):
        self.free = Plan.objects.get(code='free')
        self.pro = Plan.objects.get(code='pro')

    def payload(self, **changes) -> dict:
        return {
            'code': 'team',
            'name': 'Team',
            'description': 'For growing teams',
            'monthly_price': '199.00',
            'annual_price': '1990.00',
            'trial_days': 14,
            'is_public': True,
            'is_default': False,
            'entitlements': LIMITS,
            **changes,
        }

    def stored(self, plan, **changes) -> dict:
        data = {
            **self.client.get(self.detail_url(plan)).data,
            **changes,
        }
        return {key: data[key] for key in self.payload() if key != 'code'}

    def detail_url(self, plan):
        return reverse('platform:plans-detail', args=[plan.pk])

    def create(self, **changes):
        return self.client.post(
            self.list_url, data=self.payload(**changes), format='json'
        )

    def put(self, plan, **changes):
        return self.client.put(
            self.detail_url(plan), data=self.stored(plan, **changes), format='json'
        )

    def run_action(self, plan, name):
        return self.client.post(reverse(f'platform:plans-{name}', args=[plan.pk]))

    def errors(self, response) -> dict:
        self.assertEqual(response.status_code, http_status.HTTP_400_BAD_REQUEST)
        return response.data['error']['details']


class PlanPermissionTestCase(PlansTestCase):
    def test_reads_and_writes_by_role(self):
        writes = [
            self.create,
            lambda: self.client.put(self.detail_url(self.pro), data={}, format='json'),
            lambda: self.run_action(self.pro, 'deactivate'),
            lambda: self.run_action(self.pro, 'reactivate'),
        ]
        cases = [
            (
                None,
                http_status.HTTP_401_UNAUTHORIZED,
                http_status.HTTP_401_UNAUTHORIZED,
            ),
            ('none', http_status.HTTP_403_FORBIDDEN, http_status.HTTP_403_FORBIDDEN),
            ('support', http_status.HTTP_200_OK, http_status.HTTP_403_FORBIDDEN),
        ]
        for role, read_status, write_status in cases:
            if role == 'none':
                self.client.force_authenticate(user=UserFactory())
            elif role:
                self.authenticate_staff(role)
            with self.subTest(role=role):
                for url in (self.list_url, self.detail_url(self.pro)):
                    self.assertEqual(self.client.get(url).status_code, read_status)
                for write in writes:
                    self.assertEqual(write().status_code, write_status)
        self.assertFalse(Plan.objects.filter(code='team').exists())

    def test_there_is_no_delete_or_patch(self):
        self.authenticate_staff('admin')
        for method in ('delete', 'patch'):
            response = getattr(self.client, method)(self.detail_url(self.pro))
            self.assertEqual(
                response.status_code, http_status.HTTP_405_METHOD_NOT_ALLOWED
            )


class PlanListTestCase(PlansTestCase):
    def test_lists_every_plan_with_its_subscriptions(self):
        self.authenticate_staff('support')
        hidden = PlanFactory(is_public=False, is_active=False)
        OrganizationFactory()
        deleted = OrganizationFactory()
        Subscription.objects.update(plan=self.pro)
        deleted.is_active = False
        deleted.save(update_fields=['is_active'])
        response = self.client.get(self.list_url)
        self.assertEqual(response.status_code, http_status.HTTP_200_OK)
        plans = {plan['code']: plan for plan in response.data}
        self.assertFalse(plans[hidden.code]['is_active'])
        self.assertEqual(plans['pro']['subscriptions_count'], 1)
        self.assertEqual(plans['free']['subscriptions_count'], 0)
        self.assertEqual(plans['pro']['entitlements']['storage_mb'], 5120)

    def test_query_count_does_not_grow(self):
        self.authenticate_staff('support')
        PlanFactory.create_batch(5)
        with self.assertNumQueries(1):
            self.client.get(self.list_url)


class PlanCreateTestCase(PlansTestCase):
    def setUp(self):
        super().setUp()
        self.staff = self.authenticate_staff('admin')

    def test_create(self):
        response = self.create()
        self.assertEqual(response.status_code, http_status.HTTP_201_CREATED)
        self.assertEqual(response.data['entitlements'], LIMITS)
        self.assertEqual(response.data['subscriptions_count'], 0)
        self.assertTrue(response.data['is_active'])
        self.assertFalse(response.data['is_free'])
        self.assertEqual(
            [plan.code for plan in Plan.objects.offered()], ['free', 'pro', 'team']
        )
        event = AuditEvent.objects.get(action=AuditActionChoices.PLATFORM_PLAN_CREATED)
        self.assertIsNone(event.organization_id)
        self.assertEqual(event.actor_type, AuditActorTypeChoices.PLATFORM)
        self.assertEqual(event.actor_user, self.staff)
        self.assertEqual((event.target_type, event.target_label), ('plan', 'Team'))

    def test_one_price_is_enough(self):
        response = self.create(annual_price=None)
        self.assertEqual(response.status_code, http_status.HTTP_201_CREATED)

    def test_validation(self):
        whole = 'Enter a whole number, zero or more.'
        cases = [
            (
                {'monthly_price': None, 'annual_price': None},
                'monthly_price',
                'Enter at least one price.',
            ),
            ({'monthly_price': '4.99'}, 'monthly_price', 'Enter R$ 5.00 or more.'),
            ({'annual_price': '0.00'}, 'annual_price', 'Enter R$ 5.00 or more.'),
            ({'code': 'pro'}, 'code', 'This code is already in use.'),
            (
                {'code': 'Big Plan'},
                'code',
                'Use lowercase letters, numbers and hyphens.',
            ),
            ({'trial_days': -1}, 'trial_days', whole),
            ({'trial_days': 'x'}, 'trial_days', whole),
            (
                {'is_default': True, 'trial_days': 0},
                'trial_days',
                'The default plan needs trial days.',
            ),
        ]
        for changes, field, message in cases:
            with self.subTest(changes=changes):
                self.assertEqual(
                    self.errors(self.create(**changes)), {field: [message]}
                )

    def test_invalid_entitlements(self):
        errors = self.errors(
            self.create(entitlements={'max_seats': 3, 'max_members': -1, 'audit': 1})
        )
        self.assertEqual(
            errors,
            {
                'entitlements': {
                    'max_seats': ['Unknown entitlement.'],
                    'max_members': ['Enter a whole number, zero or more.'],
                    'audit': ['Enter true or false.'],
                }
            },
        )
        for key, maximum in (
            ('audit_retention_days', 36500),
            ('max_members', 2147483647),
        ):
            with self.subTest(key=key):
                errors = self.errors(self.create(entitlements={key: maximum + 1}))
                self.assertEqual(
                    errors, {'entitlements': {key: [f'Enter {maximum} or less.']}}
                )
        self.errors(self.create(entitlements=[]))
        self.assertFalse(Plan.objects.filter(code='team').exists())

    def test_default_moves_to_the_new_plan(self):
        self.assertEqual(
            self.create(is_default=True).status_code, http_status.HTTP_201_CREATED
        )
        self.assertEqual(Plan.objects.default().code, 'team')


class PlanUpdateTestCase(PlansTestCase):
    def setUp(self):
        super().setUp()
        self.authenticate_staff('admin')

    def test_update_records_the_changed_fields(self):
        response = self.put(
            self.pro,
            monthly_price='149.00',
            entitlements={**self.pro.entitlements, 'max_members': 30},
        )
        self.assertEqual(response.status_code, http_status.HTTP_200_OK)
        self.assertEqual(response.data['monthly_price'], '149.00')
        event = AuditEvent.objects.get(action=AuditActionChoices.PLATFORM_PLAN_UPDATED)
        self.assertEqual(
            event.changes,
            [
                {'field': 'monthly_price', 'before': '99.00', 'after': '149.00'},
                {'field': 'max_members', 'before': 25, 'after': 30},
            ],
        )

    def test_nothing_changed_records_nothing(self):
        self.assertEqual(self.put(self.pro).status_code, http_status.HTTP_200_OK)
        self.assertFalse(
            AuditEvent.objects.filter(
                action=AuditActionChoices.PLATFORM_PLAN_UPDATED
            ).exists()
        )

    def test_omitted_entitlements_keep_their_value(self):
        self.put(self.pro, entitlements={'max_teams': 20})
        self.pro.refresh_from_db()
        self.assertEqual(self.pro.entitlements['max_teams'], 20)
        self.assertEqual(self.pro.entitlements['max_members'], 25)

    def test_code_is_ignored(self):
        data = {**self.stored(self.pro), 'code': 'renamed', 'is_free': True}
        response = self.client.put(self.detail_url(self.pro), data=data, format='json')
        self.assertEqual(response.data['code'], 'pro')
        self.assertFalse(response.data['is_free'])

    def test_free_plan_costs_nothing(self):
        self.assertEqual(
            self.put(self.free, name='Starter').status_code, http_status.HTTP_200_OK
        )
        self.assertEqual(
            self.errors(self.put(self.free, monthly_price='10.00')),
            {'monthly_price': ['The free plan costs nothing.']},
        )
        self.assertIn(
            'is_default',
            self.errors(self.put(self.free, is_default=True, trial_days=7)),
        )

    def test_default_rules(self):
        self.assertEqual(
            self.errors(self.put(self.pro, is_default=False)),
            {'is_default': ['Choose another default plan instead.']},
        )
        self.assertEqual(
            self.errors(self.put(self.pro, trial_days=0)),
            {'trial_days': ['The default plan needs trial days.']},
        )
        inactive = PlanFactory(is_active=False, trial_days=7)
        self.assertIn('is_default', self.errors(self.put(inactive, is_default=True)))
        other = PlanFactory(trial_days=7)
        self.assertEqual(
            self.put(other, is_default=True).status_code, http_status.HTTP_200_OK
        )
        self.assertEqual(Plan.objects.default(), other)

    def test_unknown_plan_is_404(self):
        url = reverse('platform:plans-detail', args=[0])
        self.assertEqual(
            self.client.put(url, data={}, format='json').status_code,
            http_status.HTTP_404_NOT_FOUND,
        )


class PlanActivationTestCase(PlansTestCase):
    def setUp(self):
        super().setUp()
        self.authenticate_staff('admin')

    def test_deactivate_and_reactivate(self):
        plan = PlanFactory()
        organization = OrganizationFactory()
        Subscription.objects.filter(organization=organization).update(plan=plan)
        response = self.run_action(plan, 'deactivate')
        self.assertEqual(response.status_code, http_status.HTTP_200_OK)
        self.assertFalse(response.data['is_active'])
        self.assertEqual(response.data['subscriptions_count'], 1)
        self.assertNotIn(plan, Plan.objects.offered())
        self.assertEqual(
            Subscription.objects.get(organization=organization).plan_id, plan.pk
        )
        self.assertEqual(
            self.run_action(plan, 'deactivate').status_code,
            http_status.HTTP_409_CONFLICT,
        )
        self.assertTrue(self.run_action(plan, 'reactivate').data['is_active'])
        self.assertIn(plan, Plan.objects.offered())
        self.assertEqual(
            self.run_action(plan, 'reactivate').status_code,
            http_status.HTTP_409_CONFLICT,
        )
        self.assertEqual(
            AuditEvent.objects.filter(
                action__in=[
                    AuditActionChoices.PLATFORM_PLAN_DEACTIVATED,
                    AuditActionChoices.PLATFORM_PLAN_REACTIVATED,
                ]
            ).count(),
            2,
        )

    def test_default_and_free_stay_active(self):
        for plan in (self.free, self.pro):
            with self.subTest(plan=plan.code):
                self.assertEqual(
                    self.run_action(plan, 'deactivate').status_code,
                    http_status.HTTP_409_CONFLICT,
                )
                plan.refresh_from_db()
                self.assertTrue(plan.is_active)


class PlanAuditScopeTestCase(PlansTestCase):
    def test_session_organization_never_owns_a_plan_event(self):
        self.authenticate_staff('admin')
        session = self.client.session
        session['organization_id'] = OrganizationFactory().pk
        session.save()
        self.create()
        event = AuditEvent.objects.get(action=AuditActionChoices.PLATFORM_PLAN_CREATED)
        self.assertIsNone(event.organization_id)
        self.assertEqual(event.organization_name, '')

    def test_plan_events_are_outside_the_account_scope(self):
        self.authenticate_staff('admin')
        self.create()
        url = reverse('platform:audit_events-list')
        action = AuditActionChoices.PLATFORM_PLAN_CREATED
        everything = self.client.get(url, {'action': action})
        self.assertEqual(everything.data['count'], 1)
        for scope in ('account', 'organization'):
            with self.subTest(scope=scope):
                response = self.client.get(url, {'action': action, 'scope': scope})
                self.assertEqual(response.data['count'], 0)
