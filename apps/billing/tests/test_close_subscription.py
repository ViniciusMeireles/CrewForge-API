from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework import status as http_status

from apps.accounts.models.organization import Organization
from apps.audit.choices import AuditActionChoices
from apps.audit.models.audit_event import AuditEvent
from apps.billing import payments, tasks
from apps.billing.factories.payments import BillingProfileFactory
from apps.billing.models.invoice import Invoice
from apps.billing.models.subscription import Subscription
from apps.billing.tests.helpers import add_overdue, make_delinquent, make_paid, pro_plan
from apps.billing.tests.test_payment_views import BillingTestCase


@override_settings(BILLING_DELINQUENCY_ENABLED=True)
class ImmediateCancelTestCase(BillingTestCase):
    def canceled(self):
        return AuditEvent.objects.filter(
            action=AuditActionChoices.BILLING_SUBSCRIPTION_CANCELED
        )

    def test_cancels_at_once_in_every_delinquent_state(self):
        for status in ('past_due', 'restricted', 'suspended'):
            with self.subTest(status=status):
                gateway_id = make_delinquent(
                    self.organization, status
                ).gateway_subscription_id
                response = self.post('subscription-cancel', {'immediate': True})
                self.assertEqual(response.status_code, http_status.HTTP_200_OK)
                self.assertEqual(response.data['status'], 'active')
                self.assertEqual(response.data['plan']['code'], 'free')
                self.assertIsNone(response.data['delinquency'])
                self.assertIsNone(response.data['cycle'])
                self.assertFalse(Invoice.objects.open().exists())
                self.assertNotIn(gateway_id, self.gateway_state.subscriptions)
        event = self.canceled().first()
        self.assertEqual(event.metadata, {'reason': 'owner_immediate'})
        self.assertEqual(event.actor_member_id, self.organization.owner.pk)

    def test_writes_work_again(self):
        make_delinquent(self.organization, 'restricted')
        payload = {'name': 'Core', 'slug': 'core'}
        url = reverse('teams:teams-list')
        self.assertEqual(
            self.client.post(url, payload, format='json').status_code,
            http_status.HTTP_403_FORBIDDEN,
        )
        self.post('subscription-cancel')
        self.assertEqual(
            self.client.post(url, payload, format='json').status_code,
            http_status.HTTP_201_CREATED,
        )

    def test_mismatch_changes_nothing(self):
        make_paid(self.organization)
        response = self.post('subscription-cancel', {'immediate': True})
        self.assertEqual(response.status_code, http_status.HTTP_409_CONFLICT)
        self.assertEqual(response.data['error']['code'], 'INVALID_STATE')
        self.assertFalse(self.subscription.cancel_at_period_end)
        add_overdue(self.subscription, days=2)
        response = self.post('subscription-cancel', {'immediate': False})
        self.assertEqual(response.status_code, http_status.HTTP_409_CONFLICT)
        self.assertEqual(self.subscription.status, 'past_due')

    def test_active_still_schedules(self):
        make_paid(self.organization)
        response = self.post('subscription-cancel', {'immediate': False})
        self.assertEqual(response.status_code, http_status.HTTP_200_OK)
        self.assertTrue(response.data['cancel_at_period_end'])

    def test_already_scheduled_is_canceled_at_once(self):
        make_paid(self.organization)
        self.post('subscription-cancel')
        add_overdue(self.subscription, days=8, kind='proration')
        self.assertEqual(self.subscription.status, 'restricted')
        response = self.post('subscription-cancel', {'immediate': True})
        self.assertEqual(response.status_code, http_status.HTTP_200_OK)
        self.assertIsNone(self.subscription.cycle)
        self.assertEqual(len(self.gateway_calls('cancel_payment')), 1)

    def test_an_invoice_just_paid_is_409(self):
        make_delinquent(self.organization, 'restricted')
        invoice = Invoice.objects.get()
        self.fake_gateway.set_status(invoice.gateway_id, 'paid')
        response = self.post('subscription-cancel', {'immediate': True})
        self.assertEqual(response.status_code, http_status.HTTP_409_CONFLICT)
        self.assertEqual(self.subscription.status, 'restricted')
        self.assertFalse(self.gateway_calls('delete_subscription'))

    def test_failed_second_call_is_completed_by_the_next_attempt(self):
        make_delinquent(self.organization, 'restricted')
        add_overdue(self.subscription, days=3, kind='proration')
        from apps.billing.gateways.base import GatewayError

        with (
            mock.patch(
                'apps.billing.gateways.fake.FakeGateway.delete_subscription',
                side_effect=GatewayError('down'),
            ),
            self.assertLogs('apps.billing', level='WARNING'),
        ):
            response = self.post('subscription-cancel', {'immediate': True})
        self.assertEqual(response.status_code, http_status.HTTP_502_BAD_GATEWAY)
        self.assertEqual(self.subscription.status, 'restricted')
        response = self.post('subscription-cancel', {'immediate': True})
        self.assertEqual(response.status_code, http_status.HTTP_200_OK)
        self.assertEqual(self.gateway_state.subscriptions, {})

    def test_a_lost_dispute_is_waived_without_a_gateway_cancellation(self):
        make_paid(self.organization)
        overdue = add_overdue(self.subscription, days=2, kind='proration')
        self.fake_gateway.dispute(overdue.gateway_id)
        payments.sync_invoice(overdue.gateway_id)
        self.post('subscription-cancel', {'immediate': True})
        self.assertFalse(self.gateway_calls('cancel_payment'))
        self.assertEqual(Invoice.objects.get().status, 'canceled')
        self.assertEqual(self.subscription.status, 'active')

    def test_plan_changes_are_refused(self):
        make_delinquent(self.organization, 'past_due')
        for response in (
            self.post('subscription-change', {'plan': 'pro', 'cycle': 'annual'}),
            self.client.get(
                reverse('billing:subscription-preview'),
                {'plan': 'pro', 'cycle': 'annual'},
            ),
        ):
            self.assertEqual(response.status_code, http_status.HTTP_409_CONFLICT)
            self.assertEqual(
                response.data['error']['message'],
                'Pay the overdue invoices before changing your plan.',
            )
        self.assertEqual(self.subscription.cycle, 'monthly')

    def test_period_end_of_a_delinquent_cancellation(self):
        make_paid(self.organization)
        self.post('subscription-cancel')
        add_overdue(self.subscription, days=8, kind='proration')
        Subscription.objects.filter(pk=self.subscription.pk).update(
            current_period_end=timezone.now() - timedelta(minutes=1)
        )
        self.gateway_state.fail_next = True
        with self.assertLogs('apps.billing', level='WARNING'):
            self.assertEqual(tasks.apply_period_end(), 0)
        self.assertEqual(tasks.apply_period_end(), 1)
        self.assertEqual(self.subscription.status, 'active')
        self.assertEqual(self.canceled().get().metadata, {'reason': 'period_end'})
        self.assertFalse(Invoice.objects.open().exists())

    def test_overdue_invoices_come_first(self):
        make_paid(self.organization)
        overdue = add_overdue(self.subscription, days=2)
        newer = self.fake_gateway.add_recurring(
            self.subscription.gateway_subscription_id, timezone.localdate()
        )
        payments.sync_invoice(newer.id)
        response = self.client.get(reverse('billing:invoices'))
        self.assertEqual(response.data['results'][0]['id'], overdue.pk)
        self.assertEqual(response.data['count'], 2)

    def test_negotiated_price_ends_with_the_subscription(self):
        make_paid(self.organization)
        Subscription.objects.filter(pk=self.subscription.pk).update(
            negotiated_price=Decimal('50.00'), negotiated_reason='x'
        )
        add_overdue(self.subscription, days=2)
        self.post('subscription-cancel')
        self.assertIsNone(self.subscription.negotiated_price)


class DeleteOrganizationTestCase(BillingTestCase):
    def delete(self):
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.delete(
                reverse('accounts:organizations-detail', args=[self.organization.pk])
            )

    def is_active(self):
        return Organization.objects.get(pk=self.organization.pk).is_active

    def test_charges_are_canceled(self):
        make_paid(self.organization)
        charge = self.fake_gateway.add_recurring(
            self.subscription.gateway_subscription_id, timezone.localdate()
        )
        payments.sync_invoice(charge.id)
        with mock.patch('apps.billing.emails.queue_billing_email') as queue:
            response = self.delete()
        self.assertEqual(response.status_code, http_status.HTTP_204_NO_CONTENT)
        self.assertFalse(self.is_active())
        self.assertEqual(self.gateway_state.subscriptions, {})
        self.assertEqual(Invoice.objects.get().status, 'canceled')
        event = AuditEvent.objects.get(
            action=AuditActionChoices.BILLING_SUBSCRIPTION_CANCELED
        )
        self.assertEqual(event.metadata, {'reason': 'organization_deleted'})
        queue.assert_not_called()

    def test_gateway_failure_keeps_the_organization(self):
        make_paid(self.organization)
        self.gateway_state.fail_next = True
        with self.assertLogs('apps.billing', level='WARNING'):
            response = self.delete()
        self.assertEqual(response.status_code, http_status.HTTP_502_BAD_GATEWAY)
        self.assertTrue(self.is_active())
        self.assertEqual(self.subscription.cycle, 'monthly')

    def test_a_paid_invoice_does_not_block_the_deletion(self):
        make_paid(self.organization)
        charge = self.fake_gateway.add_recurring(
            self.subscription.gateway_subscription_id, timezone.localdate()
        )
        payments.sync_invoice(charge.id)
        self.fake_gateway.set_status(charge.id, 'paid')
        self.assertEqual(self.delete().status_code, http_status.HTTP_204_NO_CONTENT)
        self.assertEqual(Invoice.objects.get().status, 'paid')

    def test_pending_change_is_discarded(self):
        BillingProfileFactory(organization=self.organization)
        payments.change_plan(self.organization, pro_plan(), 'monthly')
        self.assertEqual(self.delete().status_code, http_status.HTTP_204_NO_CONTENT)
        self.assertEqual(self.gateway_state.subscriptions, {})

    def test_unpaid_organization_is_deleted_without_gateway_calls(self):
        before = self.subscription.status, self.subscription.plan_id
        self.assertEqual(self.delete().status_code, http_status.HTTP_204_NO_CONTENT)
        after = self.subscription.status, self.subscription.plan_id
        self.assertEqual(after, before)
        self.assertEqual(self.gateway_state.calls, [])
