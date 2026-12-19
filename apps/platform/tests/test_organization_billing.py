from decimal import Decimal

from django.urls import reverse
from django.utils import timezone
from rest_framework import status as http_status
from rest_framework.test import APITestCase

from apps.accounts.factories.organizations import OrganizationFactory
from apps.accounts.factories.users import UserFactory
from apps.accounts.tests.mixins import APITestCaseMixin
from apps.audit.choices import AuditActionChoices, AuditActorTypeChoices
from apps.audit.models.audit_event import AuditEvent
from apps.billing import payments
from apps.billing.factories.payments import InvoiceFactory
from apps.billing.factories.plans import PlanFactory
from apps.billing.models.subscription import Subscription
from apps.billing.tests.helpers import FakeGatewayMixin, make_paid
from apps.platform.tests.mixins import PlatformTestMixin


class OrganizationBillingTestCase(
    FakeGatewayMixin, PlatformTestMixin, APITestCaseMixin, APITestCase
):
    def setUp(self):
        super().setUp()
        self.organization = OrganizationFactory()

    def url(self, name):
        return reverse(f'platform:organizations-{name}', args=[self.organization.pk])

    def set_price(self, price='79.00', reason='Sales deal'):
        return self.client.post(
            self.url('negotiated-price'),
            data={'price': price, 'reason': reason},
            format='json',
        )

    def remove_price(self, reason='Deal ended'):
        return self.client.post(
            self.url('remove-negotiated-price'), data={'reason': reason}, format='json'
        )

    def subscription(self) -> Subscription:
        return Subscription.objects.get(organization=self.organization)

    def gateway_value(self):
        return self.gateway_state.subscriptions[
            self.subscription().gateway_subscription_id
        ]['value']


class PermissionTestCase(OrganizationBillingTestCase):
    def test_by_role(self):
        make_paid(self.organization)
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
                for name in ('subscription', 'invoices'):
                    response = self.client.get(self.url(name))
                    self.assertEqual(response.status_code, read_status)
                self.assertEqual(self.set_price().status_code, write_status)
                self.assertEqual(self.remove_price().status_code, write_status)
        self.assertIsNone(self.subscription().negotiated_price)


class SubscriptionTestCase(OrganizationBillingTestCase):
    def setUp(self):
        super().setUp()
        self.authenticate_staff('support')

    def test_paid(self):
        subscription = make_paid(self.organization)
        data = self.client.get(self.url('subscription')).data
        self.assertEqual(data['plan']['code'], 'pro')
        self.assertEqual(data['cycle'], 'monthly')
        self.assertEqual(data['plan_price'], '99.00')
        self.assertIsNone(data['negotiated_price'])
        self.assertEqual(data['minimum_price'], '5.00')
        self.assertEqual(
            data['next_charge'],
            {
                'amount': '99.00',
                'date': subscription.paid_period_end().date().isoformat(),
            },
        )

    def test_trial_has_no_price(self):
        data = self.client.get(self.url('subscription')).data
        self.assertIsNone(data['plan_price'])
        self.assertIsNone(data['next_charge'])
        self.assertIsNone(data['cycle'])

    def test_missing_subscription_is_404(self):
        self.subscription().delete()
        response = self.client.get(self.url('subscription'))
        self.assertEqual(response.status_code, http_status.HTTP_404_NOT_FOUND)

    def test_invoices_are_paginated_and_scoped_without_links(self):
        InvoiceFactory.create_batch(11, subscription=self.subscription())
        InvoiceFactory(
            subscription=Subscription.objects.get(organization=OrganizationFactory())
        )
        data = self.client.get(self.url('invoices')).data
        self.assertEqual(data['count'], 11)
        self.assertEqual(len(data['results']), 10)
        self.assertNotIn('payment_url', data['results'][0])


class NegotiatedPriceTestCase(OrganizationBillingTestCase):
    def setUp(self):
        super().setUp()
        self.staff = self.authenticate_staff('admin')

    def test_set_change_and_remove(self):
        make_paid(self.organization)
        response = self.set_price()
        self.assertEqual(response.status_code, http_status.HTTP_200_OK)
        self.assertEqual(response.data['negotiated_price'], '79.00')
        self.assertEqual(response.data['negotiated_reason'], 'Sales deal')
        self.assertEqual(response.data['plan_price'], '99.00')
        self.assertEqual(response.data['next_charge']['amount'], '79.00')
        self.assertEqual(self.gateway_value(), Decimal('79.00'))
        event = AuditEvent.objects.get(
            action=AuditActionChoices.PLATFORM_SUBSCRIPTION_PRICE_NEGOTIATED
        )
        self.assertEqual(event.organization_id, self.organization.pk)
        self.assertEqual(event.actor_type, AuditActorTypeChoices.PLATFORM)
        self.assertEqual(event.actor_user, self.staff)
        self.assertEqual(event.metadata, {'reason': 'Sales deal'})
        self.assertEqual(
            event.changes,
            [{'field': 'negotiated_price', 'before': None, 'after': '79.00'}],
        )
        self.assertEqual(self.set_price('69.90').data['next_charge']['amount'], '69.90')
        response = self.remove_price()
        self.assertIsNone(response.data['negotiated_price'])
        self.assertEqual(response.data['negotiated_reason'], '')
        self.assertEqual(response.data['next_charge']['amount'], '99.00')
        self.assertEqual(self.gateway_value(), Decimal('99.00'))
        self.assertTrue(
            AuditEvent.objects.filter(
                action=AuditActionChoices.PLATFORM_SUBSCRIPTION_PRICE_REMOVED,
                metadata={'reason': 'Deal ended'},
            ).exists()
        )

    def test_validation(self):
        make_paid(self.organization)
        cases = [
            (('4.99', 'Deal'), {'price': ['Enter R$ 5.00 or more.']}),
            (('79.00', '  '), {'reason': ['Enter a reason.']}),
        ]
        for args, details in cases:
            with self.subTest(args=args):
                response = self.set_price(*args)
                self.assertEqual(response.status_code, http_status.HTTP_400_BAD_REQUEST)
                self.assertEqual(response.data['error']['details'], details)
        self.assertEqual(
            self.remove_price('').status_code, http_status.HTTP_400_BAD_REQUEST
        )

    def test_refused_states(self):
        conflict = http_status.HTTP_409_CONFLICT
        self.assertEqual(self.set_price().status_code, conflict)
        make_paid(self.organization)
        self.assertEqual(self.remove_price().status_code, conflict)
        smaller = PlanFactory(monthly_price=Decimal('49.00'))
        payments.change_plan(self.organization, smaller, 'monthly')
        self.assertEqual(self.set_price().status_code, conflict)
        payments.resume(self.organization)
        payments.cancel(self.organization)
        self.assertEqual(self.set_price().status_code, conflict)
        payments.resume(self.organization)
        self.organization.is_active = False
        self.organization.save(update_fields=['is_active'])
        self.assertEqual(self.set_price().status_code, conflict)
        self.assertIsNone(self.subscription().negotiated_price)

    def test_gateway_failure_changes_nothing(self):
        make_paid(self.organization)
        self.gateway_state.fail_next = True
        response = self.set_price()
        self.assertEqual(response.status_code, http_status.HTTP_502_BAD_GATEWAY)
        self.assertIsNone(self.subscription().negotiated_price)
        self.assertFalse(
            AuditEvent.objects.filter(
                action=AuditActionChoices.PLATFORM_SUBSCRIPTION_PRICE_NEGOTIATED
            ).exists()
        )


class BillingOverviewTestCase(OrganizationBillingTestCase):
    def test_mrr_counts_and_filter_agree(self):
        negotiated = OrganizationFactory()
        annual = OrganizationFactory()
        suspended = OrganizationFactory()
        deleted = OrganizationFactory()
        make_paid(self.organization)
        make_paid(negotiated)
        make_paid(annual, cycle='annual')
        make_paid(suspended)
        make_paid(deleted)
        by_organization = Subscription.objects.filter
        by_organization(organization=negotiated).update(
            negotiated_price=Decimal('50.00'),
            status='past_due',
            delinquent_since=timezone.localdate(),
        )
        by_organization(organization=suspended).update(
            status='suspended', delinquent_since=timezone.localdate()
        )
        deleted.is_active = False
        deleted.save(update_fields=['is_active'])
        by_organization(organization=OrganizationFactory()).update(
            status='trialing', trial_ends_at=timezone.now()
        )
        self.authenticate_staff('support')
        data = self.client.get(reverse('platform:overview')).data
        self.assertEqual(data['mrr'], '231.50')
        expected = {
            'trialing': ('organizations_trialing', 1),
            'past_due': ('organizations_past_due', 1),
            'restricted': ('organizations_restricted', 0),
            'suspended': ('organizations_billing_suspended', 1),
        }
        for billing_status, (key, count) in expected.items():
            with self.subTest(billing_status=billing_status):
                response = self.client.get(
                    reverse('platform:organizations-list'),
                    {'billing_status': billing_status},
                )
                self.assertEqual(data[key], count)
                self.assertEqual(response.data['count'], count)

    def test_unknown_billing_status_is_400(self):
        self.authenticate_staff('support')
        response = self.client.get(
            reverse('platform:organizations-list'), {'billing_status': 'late'}
        )
        self.assertEqual(response.status_code, http_status.HTTP_400_BAD_REQUEST)

    def test_no_paid_subscription(self):
        self.authenticate_staff('support')
        self.assertEqual(
            self.client.get(reverse('platform:overview')).data['mrr'], '0.00'
        )
