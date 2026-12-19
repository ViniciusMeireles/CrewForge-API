from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from io import StringIO
from types import SimpleNamespace
from unittest import mock

from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import SimpleTestCase, TestCase, override_settings

from apps.accounts.factories.organizations import OrganizationFactory
from apps.audit.choices import AuditActionChoices
from apps.audit.models.audit_event import AuditEvent
from apps.billing import delinquency, payments, tasks
from apps.billing.factories.payments import BillingProfileFactory
from apps.billing.gateways.base import GatewayError
from apps.billing.models.invoice import Invoice
from apps.billing.models.subscription import Subscription
from apps.billing.tests.helpers import (
    FakeGatewayMixin,
    add_overdue,
    make_delinquent,
    make_paid,
    pro_plan,
)

DAY = date(2026, 12, 19)


def invoice(days=None, disputed=None, amount='99.00'):
    disputed_at = None if disputed is None else DAY - timedelta(days=disputed)
    return SimpleNamespace(
        due_date=DAY - timedelta(days=days if days is not None else 0),
        disputed_at=disputed_at,
        amount=Decimal(amount),
    )


class EvaluateTestCase(SimpleTestCase):
    def test_days_overdue(self):
        cases = {
            0: 'active',
            1: 'past_due',
            7: 'past_due',
            8: 'restricted',
            21: 'restricted',
            22: 'suspended',
            52: 'suspended',
            53: 'suspended',
            59: 'suspended',
            60: 'suspended',
        }
        for days, status in cases.items():
            with self.subTest(days=days):
                state = delinquency.evaluate([invoice(days)], DAY)
                self.assertEqual(state.status, status)
                if status != 'active':
                    self.assertEqual((state.reason, state.days), ('overdue', days))

    def test_warning_starts_on_day_53(self):
        for days, due in ((52, False), (53, True), (60, True)):
            with self.subTest(days=days):
                self.assertEqual(
                    delinquency.warning_is_due(DAY - timedelta(days=days), DAY), due
                )

    def test_nothing_overdue(self):
        self.assertEqual(delinquency.evaluate([], DAY).status, 'active')

    def test_the_oldest_invoice_decides(self):
        state = delinquency.evaluate([invoice(3), invoice(10), invoice(1)], DAY)
        self.assertEqual((state.status, state.days), ('restricted', 10))
        self.assertEqual((state.amount, state.invoices), (Decimal('297.00'), 3))

    def test_disputes(self):
        cases = [
            ([invoice(30, disputed=0)], 'restricted', 'dispute', 0),
            ([invoice(30, disputed=7)], 'restricted', 'dispute', 7),
            ([invoice(30, disputed=22)], 'suspended', 'dispute', 22),
            ([invoice(3), invoice(30, disputed=0)], 'restricted', 'dispute', 3),
            ([invoice(9), invoice(30, disputed=0)], 'restricted', 'overdue', 9),
            ([invoice(9), invoice(60, disputed=22)], 'suspended', 'dispute', 22),
        ]
        for invoices, status, reason, days in cases:
            with self.subTest(status=status, reason=reason, days=days):
                state = delinquency.evaluate(invoices, DAY)
                self.assertEqual(
                    (state.status, state.reason, state.days), (status, reason, days)
                )

    def test_next_step(self):
        since = DAY - timedelta(days=3)
        cases = [
            ('past_due', ('restricted', since + timedelta(days=8))),
            ('restricted', ('suspended', since + timedelta(days=22))),
            ('suspended', ('closed', since + timedelta(days=60))),
        ]
        for status, expected in cases:
            with self.subTest(status=status):
                self.assertEqual(
                    delinquency.next_step_on(status, since, None, DAY), expected
                )

    def test_next_step_is_never_in_the_past(self):
        since = DAY - timedelta(days=12)
        self.assertEqual(
            delinquency.next_step_on('past_due', since, None, DAY),
            ('restricted', DAY + timedelta(days=1)),
        )

    def test_closure_waits_for_the_warning(self):
        since = DAY - timedelta(days=70)
        self.assertEqual(
            delinquency.closure_date(since, None, DAY), DAY + timedelta(days=7)
        )
        self.assertEqual(
            delinquency.closure_date(since, DAY - timedelta(days=7), DAY), DAY
        )

    def test_today_follows_the_billing_calendar(self):
        with mock.patch(
            'django.utils.timezone.now',
            return_value=datetime(2026, 12, 20, 1, 0, tzinfo=UTC),
        ):
            self.assertEqual(delinquency.today(), DAY)


@override_settings(BILLING_DELINQUENCY_ENABLED=True)
class DelinquencyTestCase(FakeGatewayMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.organization = OrganizationFactory()
        self.paid = make_paid(self.organization)

    @property
    def subscription(self) -> Subscription:
        return Subscription.objects.get(pk=self.paid.pk)

    def events(self, name):
        return AuditEvent.objects.filter(action=AuditActionChoices[name])

    def queued(self, queue):
        return [call.args[0] for call in queue.call_args_list]


class RefreshTestCase(DelinquencyTestCase):
    def test_overdue_webhook_starts_the_timeline(self):
        with mock.patch('apps.billing.emails.queue_billing_email') as queue:
            overdue = add_overdue(self.paid, days=1)
        subscription = self.subscription
        self.assertEqual(subscription.status, 'past_due')
        self.assertEqual(subscription.delinquent_since, overdue.due_date)
        event = self.events('BILLING_SUBSCRIPTION_PAST_DUE').get()
        self.assertEqual(event.actor_type, 'system')
        self.assertEqual(
            event.metadata,
            {
                'reason': 'overdue',
                'since': overdue.due_date.isoformat(),
                'overdue_amount': '99.00',
            },
        )
        self.assertEqual(
            event.changes,
            [{'field': 'status', 'before': 'active', 'after': 'past_due'}],
        )
        self.assertEqual(self.queued(queue), ['InvoiceOverdueEmail'])
        self.assertEqual(
            queue.call_args.kwargs['ends_on'],
            (overdue.due_date + timedelta(days=7)).isoformat(),
        )

    def test_unchanged_status_is_silent(self):
        overdue = add_overdue(self.paid, days=1)
        with mock.patch('apps.billing.emails.queue_billing_email') as queue:
            payments.sync_invoice(overdue.gateway_id)
        queue.assert_not_called()
        self.assertEqual(self.events('BILLING_SUBSCRIPTION_PAST_DUE').count(), 1)

    def test_payment_restores_access(self):
        overdue = add_overdue(self.paid, days=10)
        self.assertEqual(self.subscription.status, 'restricted')
        self.fake_gateway.set_status(overdue.gateway_id, 'paid')
        payments.sync_invoice(overdue.gateway_id)
        subscription = self.subscription
        self.assertEqual(subscription.status, 'active')
        self.assertIsNone(subscription.delinquent_since)
        event = self.events('BILLING_SUBSCRIPTION_REACTIVATED').get()
        self.assertEqual(event.metadata['reason'], 'settled')
        self.assertEqual(event.metadata['since'], overdue.due_date.isoformat())

    def test_every_counting_invoice_must_be_paid(self):
        oldest = add_overdue(self.paid, days=30)
        newest = add_overdue(self.paid, days=2)
        self.assertEqual(self.subscription.status, 'suspended')
        self.fake_gateway.set_status(oldest.gateway_id, 'paid')
        payments.sync_invoice(oldest.gateway_id)
        subscription = self.subscription
        self.assertEqual(subscription.status, 'past_due')
        self.assertEqual(subscription.delinquent_since, newest.due_date)

    def test_unpaid_proration_counts(self):
        add_overdue(self.paid, days=8, kind='proration')
        self.assertEqual(self.subscription.status, 'restricted')

    def test_unpaid_pending_change_does_not_count(self):
        organization = OrganizationFactory()
        BillingProfileFactory(organization=organization)
        payments.change_plan(organization, pro_plan(), 'monthly')
        pending = Invoice.objects.get(subscription__organization=organization)
        self.fake_gateway.set_status(pending.gateway_id, 'overdue')
        with mock.patch(
            'apps.billing.delinquency.today', return_value=DAY + timedelta(days=400)
        ):
            payments.sync_invoice(pending.gateway_id)
            self.assertEqual(tasks.progress(), {})
        subscription = Subscription.objects.get(organization=organization)
        self.assertFalse(subscription.is_paid)
        self.assertFalse(subscription.is_delinquent)

    @override_settings(BILLING_DELINQUENCY_ENABLED=False)
    def test_the_switch_off_changes_nothing(self):
        add_overdue(self.paid, days=30)
        self.assertEqual(self.subscription.status, 'active')
        self.assertEqual(tasks.progress_delinquency(), {})

    def test_switching_off_restores_access_at_once(self):
        add_overdue(self.paid, days=30)
        with override_settings(BILLING_DELINQUENCY_ENABLED=False):
            detail = delinquency.delinquency_detail(self.subscription, can_manage=True)
            self.assertIsNone(detail)
            payments.cancel(self.organization)
            self.assertTrue(self.subscription.cancel_at_period_end)

    def test_constraint(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Subscription.objects.filter(pk=self.paid.pk).update(status='past_due')
        with self.assertRaises(IntegrityError), transaction.atomic():
            Subscription.objects.filter(pk=self.paid.pk).update(delinquent_since=DAY)


class DisputeTestCase(DelinquencyTestCase):
    def setUp(self):
        super().setUp()
        self.payment = self.fake_gateway.add_recurring(
            self.paid.gateway_subscription_id, delinquency.today()
        )
        self.fake_gateway.set_status(self.payment.id, 'paid')
        payments.sync_invoice(self.payment.id)

    def dispute(self):
        self.fake_gateway.dispute(self.payment.id)
        return payments.sync_invoice(self.payment.id)

    def test_refund_changes_only_the_invoice(self):
        self.fake_gateway.set_status(self.payment.id, 'refunded')
        self.assertEqual(payments.sync_invoice(self.payment.id).status, 'refunded')
        self.assertEqual(self.subscription.status, 'active')
        self.assertEqual(self.subscription.plan, pro_plan())

    def test_chargeback_restricts_at_once(self):
        disputed = self.dispute()
        self.assertEqual(disputed.status, 'overdue')
        self.assertEqual(disputed.disputed_at, delinquency.today())
        self.assertEqual(disputed.payment_url, '')
        self.assertEqual(self.subscription.status, 'restricted')
        detail = delinquency.delinquency_detail(self.subscription, can_manage=True)
        self.assertEqual((detail['reason'], detail['days_overdue']), ('dispute', 0))
        self.assertIsNone(detail['payment_url'])

    def test_dispute_date_is_set_once(self):
        first = self.dispute()
        Invoice.objects.filter(pk=first.pk).update(disputed_at=DAY)
        self.assertEqual(payments.sync_invoice(self.payment.id).disputed_at, DAY)

    def test_won_dispute_restores_access(self):
        self.dispute()
        self.fake_gateway.set_status(self.payment.id, 'paid')
        invoice = payments.sync_invoice(self.payment.id)
        self.assertIsNone(invoice.disputed_at)
        self.assertEqual(self.subscription.status, 'active')

    def test_lost_dispute_keeps_the_debt(self):
        self.dispute()
        self.fake_gateway.set_status(self.payment.id, 'refunded')
        invoice = payments.sync_invoice(self.payment.id)
        self.assertEqual(invoice.status, 'overdue')
        self.assertIsNotNone(invoice.disputed_at)
        self.assertEqual(self.subscription.status, 'restricted')

    def test_a_new_subscription_starts_without_the_old_dispute(self):
        self.dispute()
        payments.cancel(self.organization)
        self.fake_gateway.set_status(self.payment.id, 'refunded')
        self.assertEqual(payments.sync_invoice(self.payment.id).status, 'canceled')
        _subscription, _url = payments.change_plan(
            self.organization, pro_plan(), 'monthly'
        )
        first = Invoice.objects.get(status='pending')
        self.fake_gateway.set_status(first.gateway_id, 'paid')
        payments.sync_invoice(first.gateway_id)
        self.assertEqual(self.subscription.status, 'active')
        self.assertTrue(self.subscription.is_paid)

    def test_dispute_found_after_the_cancellation_does_not_follow(self):
        payments.cancel(self.organization)
        Subscription.objects.filter(pk=self.paid.pk).update(
            current_period_end=datetime(2026, 1, 1, tzinfo=UTC)
        )
        payments.apply_period_end(self.paid.pk)
        self.assertEqual(self.dispute().status, 'overdue')
        self.assertEqual(self.subscription.status, 'active')
        payments.change_plan(self.organization, pro_plan(), 'monthly')
        first = Invoice.objects.get(status='pending')
        self.fake_gateway.set_status(first.gateway_id, 'paid')
        payments.sync_invoice(first.gateway_id)
        self.assertEqual(self.subscription.status, 'active')


class ProgressTestCase(DelinquencyTestCase):
    def at(self, day):
        return mock.patch('apps.billing.delinquency.today', return_value=day)

    def test_timeline_until_the_closure(self):
        overdue = add_overdue(self.paid, days=1)
        due = overdue.due_date
        steps = [
            (2, 'past_due', []),
            (7, 'past_due', []),
            (8, 'restricted', ['OrganizationRestrictedEmail']),
            (21, 'restricted', []),
            (22, 'suspended', ['OrganizationBillingSuspendedEmail']),
            (52, 'suspended', []),
            (53, 'suspended', ['ClosureWarningEmail']),
            (54, 'suspended', []),
            (59, 'suspended', []),
            (60, 'active', ['SubscriptionCanceledEmail']),
        ]
        for days, status, sent in steps:
            with (
                self.subTest(days=days),
                self.at(due + timedelta(days=days)),
                mock.patch('apps.billing.emails.queue_billing_email') as queue,
            ):
                tasks.progress()
                self.assertEqual(self.subscription.status, status)
                self.assertEqual(self.queued(queue), sent)
        subscription = self.subscription
        self.assertTrue(subscription.plan.is_free)
        self.assertIsNone(subscription.cycle)
        self.assertEqual(
            set(Invoice.objects.values_list('status', flat=True)), {'canceled'}
        )
        event = self.events('BILLING_SUBSCRIPTION_CANCELED').get()
        self.assertEqual(
            (event.metadata, event.actor_type), ({'reason': 'nonpayment'}, 'system')
        )

    def test_no_closure_without_seven_days_of_warning(self):
        overdue = add_overdue(self.paid, days=90)
        day = overdue.due_date + timedelta(days=90)
        for extra, status in ((0, 'suspended'), (6, 'suspended'), (7, 'active')):
            with self.subTest(extra=extra), self.at(day + timedelta(days=extra)):
                tasks.progress()
                self.assertEqual(self.subscription.status, status)

    def test_a_new_debt_needs_a_new_warning(self):
        oldest = add_overdue(self.paid, days=53)
        add_overdue(self.paid, days=30)
        tasks.progress()
        self.assertIsNotNone(self.subscription.closure_warned_on)
        self.fake_gateway.set_status(oldest.gateway_id, 'paid')
        payments.sync_invoice(oldest.gateway_id)
        self.assertEqual(self.subscription.status, 'suspended')
        self.assertIsNone(self.subscription.closure_warned_on)

    def test_gateway_failure_keeps_the_status(self):
        overdue = add_overdue(self.paid, days=7)
        with (
            self.at(overdue.due_date + timedelta(days=8)),
            mock.patch(
                'apps.billing.gateways.fake.FakeGateway.get_payment',
                side_effect=GatewayError('down'),
            ),
            self.assertLogs('apps.billing.tasks', level='WARNING'),
        ):
            outcome = tasks.progress()
        self.assertEqual(outcome, {'checked': 1, 'skipped': 1})
        self.assertEqual(self.subscription.status, 'past_due')

    def test_one_failure_does_not_stop_the_others(self):
        add_overdue(self.paid, days=7)
        other = make_paid(OrganizationFactory())
        add_overdue(other, days=7)
        self.gateway_state.fail_next = True
        with (
            self.at(delinquency.today() + timedelta(days=1)),
            self.assertLogs('apps.billing.tasks', level='WARNING'),
        ):
            outcome = tasks.progress()
        self.assertEqual(outcome, {'checked': 2, 'skipped': 1, 'restricted': 1})

    def test_a_lost_payment_is_repaired_instead_of_restricting(self):
        overdue = add_overdue(self.paid, days=7)
        self.fake_gateway.set_status(overdue.gateway_id, 'paid')
        with self.at(overdue.due_date + timedelta(days=8)):
            tasks.progress()
        self.assertEqual(self.subscription.status, 'active')
        self.assertEqual(Invoice.objects.get().status, 'paid')

    def lost_payment(self):
        paid = add_overdue(self.paid, days=7)
        newer = add_overdue(self.paid, days=2)
        self.fake_gateway.set_status(paid.gateway_id, 'paid')
        return newer

    def test_syncing_one_invoice_repairs_the_others_before_restricting(self):
        newer = self.lost_payment()
        with (
            self.at(newer.due_date + timedelta(days=3)),
            mock.patch('apps.billing.emails.queue_billing_email') as queue,
        ):
            payments.sync_invoice(newer.gateway_id)
        self.assertEqual(self.subscription.status, 'past_due')
        self.assertEqual(self.subscription.delinquent_since, newer.due_date)
        self.assertNotIn('OrganizationRestrictedEmail', self.queued(queue))

    def test_syncing_keeps_the_status_when_the_others_cannot_be_read(self):
        newer = self.lost_payment()
        payment = self.fake_gateway.get_payment(newer.gateway_id)
        with (
            self.at(newer.due_date + timedelta(days=3)),
            mock.patch(
                'apps.billing.gateways.fake.FakeGateway.get_payment',
                side_effect=[payment, GatewayError('down')],
            ),
            self.assertLogs('apps.billing.payments', level='WARNING'),
        ):
            payments.sync_invoice(newer.gateway_id)
        self.assertEqual(self.subscription.status, 'past_due')

    def test_a_payment_found_at_the_closure_keeps_the_subscription(self):
        overdue = add_overdue(self.paid, days=53)
        tasks.progress()
        self.fake_gateway.set_status(overdue.gateway_id, 'paid')
        with self.at(overdue.due_date + timedelta(days=60)):
            tasks.progress()
        subscription = self.subscription
        self.assertEqual(
            (subscription.status, subscription.cycle), ('active', 'monthly')
        )

    def test_report_counts_without_writing(self):
        make_delinquent(OrganizationFactory(), 'past_due')
        with override_settings(BILLING_DELINQUENCY_ENABLED=False):
            add_overdue(self.paid, days=55)
            out = StringIO()
            call_command('delinquency_report', stdout=out)
        self.assertEqual(self.subscription.status, 'active')
        self.assertIn('past_due: 1', out.getvalue())
        self.assertIn('suspended: 1', out.getvalue())
        self.assertIn('closure warning: 1', out.getvalue())


class DetailTestCase(DelinquencyTestCase):
    def detail(self, can_manage=True):
        return delinquency.delinquency_detail(self.subscription, can_manage=can_manage)

    def test_active_has_no_detail(self):
        with self.assertNumQueries(0):
            detail = delinquency.delinquency_detail(self.paid, can_manage=True)
        self.assertIsNone(detail)

    def test_contract(self):
        overdue = add_overdue(self.paid, days=3)
        self.assertEqual(
            self.detail(),
            {
                'reason': 'overdue',
                'overdue_amount': Decimal('99.00'),
                'overdue_invoices': 1,
                'days_overdue': 3,
                'next_status': 'restricted',
                'next_status_on': overdue.due_date + timedelta(days=8),
                'pay_by': overdue.due_date + timedelta(days=7),
                'payment_url': overdue.payment_url,
            },
        )

    def test_payment_url_needs_the_owner_and_one_invoice(self):
        add_overdue(self.paid, days=3)
        self.assertIsNone(self.detail(can_manage=False)['payment_url'])
        add_overdue(self.paid, days=2)
        detail = self.detail()
        self.assertIsNone(detail['payment_url'])
        self.assertEqual(detail['overdue_invoices'], 2)
