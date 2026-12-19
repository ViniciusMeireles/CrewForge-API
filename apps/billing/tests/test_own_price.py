from datetime import timedelta
from decimal import Decimal

from django.test import TestCase
from django.utils import timezone

from apps.accounts.factories.organizations import OrganizationFactory
from apps.billing import payments, selectors
from apps.billing.backfill import backfill_subscription_prices
from apps.billing.factories.plans import PlanFactory
from apps.billing.models.plan import Plan
from apps.billing.models.subscription import Subscription
from apps.billing.tests.helpers import FakeGatewayMixin, make_paid


class OwnPriceTestCase(FakeGatewayMixin, TestCase):
    def setUp(self):
        super().setUp()
        self.organization = OrganizationFactory()
        self.plan = PlanFactory(
            monthly_price=Decimal('100.00'), annual_price=Decimal('1000.00')
        )
        self.bigger = PlanFactory(
            monthly_price=Decimal('200.00'), annual_price=Decimal('2000.00')
        )
        self.smaller = PlanFactory(
            monthly_price=Decimal('50.00'), annual_price=Decimal('500.00')
        )

    def paid(self, **kwargs) -> Subscription:
        return make_paid(self.organization, plan=self.plan, **kwargs)

    def refreshed(self) -> Subscription:
        return Subscription.objects.select_related('plan', 'organization').get(
            organization=self.organization
        )

    def reprice(self, plan, value):
        Plan.objects.filter(pk=plan.pk).update(
            monthly_price=value, annual_price=Decimal(value) * 10
        )

    def negotiate(self, value='80.00'):
        Subscription.objects.filter(organization=self.organization).update(
            negotiated_price=Decimal(value), negotiated_reason='Deal'
        )

    def gateway_value(self) -> Decimal:
        entry = self.gateway_state.subscriptions[
            self.refreshed().gateway_subscription_id
        ]
        return entry['value']

    def test_editing_the_plan_keeps_the_next_charge(self):
        self.paid()
        self.reprice(self.plan, '150.00')
        charge = selectors.next_charge(self.refreshed())
        self.assertEqual(charge['amount'], Decimal('100.00'))

    def test_resume_after_cancel_keeps_the_price(self):
        self.paid()
        payments.cancel(self.organization)
        self.reprice(self.plan, '150.00')
        payments.resume(self.organization)
        self.assertEqual(self.gateway_value(), Decimal('100.00'))

    def test_resume_works_when_the_cycle_lost_its_price(self):
        self.paid()
        payments.cancel(self.organization)
        Plan.objects.filter(pk=self.plan.pk).update(monthly_price=None)
        payments.resume(self.organization)
        self.assertEqual(self.gateway_value(), Decimal('100.00'))

    def test_scheduled_change_keeps_the_agreed_price(self):
        subscription = self.paid()
        payments.change_plan(self.organization, self.smaller, 'monthly')
        self.reprice(self.smaller, '70.00')
        self.assertEqual(
            selectors.next_charge(self.refreshed())['amount'], Decimal('50.00')
        )
        payments.apply_period_end(
            subscription.pk, subscription.paid_period_end() + timedelta(minutes=1)
        )
        subscription = self.refreshed()
        self.assertEqual(subscription.price, Decimal('50.00'))
        self.assertEqual(subscription.period_price, Decimal('50.00'))
        self.assertIsNone(subscription.scheduled_price)

    def test_activation_uses_the_price_agreed_before(self):
        self.paid()
        payments.cancel(self.organization)
        subscription = self.refreshed()
        payments.apply_period_end(
            subscription.pk, subscription.paid_period_end() + timedelta(minutes=1)
        )
        payments.change_plan(self.organization, self.bigger, 'monthly')
        self.assertEqual(self.refreshed().pending_price, Decimal('200.00'))
        self.reprice(self.bigger, '300.00')
        payment_id = next(
            key
            for key, payment in self.gateway_state.payments.items()
            if payment.subscription_id == self.refreshed().gateway_subscription_id
        )
        self.fake_gateway.set_status(payment_id, 'paid')
        payments.sync_invoice(payment_id)
        subscription = self.refreshed()
        self.assertEqual(subscription.price, Decimal('200.00'))
        self.assertEqual(subscription.period_price, Decimal('200.00'))
        self.assertIsNone(subscription.pending_price)

    def test_discarding_clears_the_pending_price(self):
        self.paid()
        payments.cancel(self.organization)
        subscription = self.refreshed()
        payments.apply_period_end(
            subscription.pk, subscription.paid_period_end() + timedelta(minutes=1)
        )
        payments.change_plan(self.organization, self.bigger, 'monthly')
        payments.discard_change(self.organization)
        self.assertIsNone(self.refreshed().pending_price)

    def test_upgrade_ends_the_negotiated_price_at_once(self):
        self.paid()
        self.negotiate()
        now = timezone.now()
        preview = payments.preview_change(self.refreshed(), self.bigger, 'monthly', now)
        self.assertEqual(preview.negotiated_price_ends.amount, Decimal('80.00'))
        self.assertEqual(preview.negotiated_price_ends.date, now.date())
        self.assertEqual(preview.charged_now, Decimal('50.00'))
        payments.change_plan(self.organization, self.bigger, 'monthly')
        subscription = self.refreshed()
        self.assertIsNone(subscription.negotiated_price)
        self.assertEqual(subscription.negotiated_reason, '')
        self.assertEqual(subscription.price, Decimal('200.00'))
        self.assertEqual(self.gateway_value(), Decimal('200.00'))

    def test_downgrade_ends_the_negotiated_price_at_the_period_end(self):
        subscription = self.paid()
        self.negotiate()
        preview = payments.preview_change(self.refreshed(), self.smaller, 'monthly')
        self.assertEqual(
            preview.negotiated_price_ends.date, subscription.paid_period_end().date()
        )
        payments.change_plan(self.organization, self.smaller, 'monthly')
        self.assertEqual(self.refreshed().negotiated_price, Decimal('80.00'))
        payments.apply_period_end(
            subscription.pk, subscription.paid_period_end() + timedelta(minutes=1)
        )
        subscription = self.refreshed()
        self.assertIsNone(subscription.negotiated_price)
        self.assertEqual(subscription.price, Decimal('50.00'))

    def test_undoing_the_downgrade_keeps_the_negotiated_price(self):
        self.paid()
        self.negotiate()
        payments.change_plan(self.organization, self.smaller, 'monthly')
        payments.resume(self.organization)
        self.assertEqual(self.refreshed().negotiated_price, Decimal('80.00'))
        self.assertEqual(self.gateway_value(), Decimal('80.00'))

    def test_no_negotiated_price_no_notice(self):
        self.paid()
        preview = payments.preview_change(self.refreshed(), self.bigger, 'monthly')
        self.assertIsNone(preview.negotiated_price_ends)

    def test_new_period_costs_the_negotiated_price(self):
        subscription = self.paid()
        self.negotiate()
        self.assertEqual(self.refreshed().period_price, Decimal('100.00'))
        payments.apply_period_end(
            subscription.pk, subscription.paid_period_end() + timedelta(minutes=1)
        )
        subscription = self.refreshed()
        self.assertEqual(subscription.period_price, Decimal('80.00'))
        self.assertEqual(subscription.price, Decimal('100.00'))

    def test_period_paid_before_the_negotiated_price_keeps_what_was_paid(self):
        subscription = self.paid()
        payment = self.fake_gateway.add_recurring(
            subscription.gateway_subscription_id, subscription.paid_period_end().date()
        )
        self.fake_gateway.set_status(payment.id, 'paid')
        payments.sync_invoice(payment.id)
        self.assertEqual(self.refreshed().period_price, Decimal('100.00'))
        self.negotiate('50.00')
        payments.apply_period_end(
            subscription.pk, subscription.paid_period_end() + timedelta(minutes=1)
        )
        subscription = self.refreshed()
        self.assertEqual(subscription.period_price, Decimal('100.00'))
        self.assertEqual(subscription.recurring_price, Decimal('50.00'))

    def test_late_payment_sets_the_period_price(self):
        subscription = self.paid()
        payment = self.fake_gateway.add_recurring(
            subscription.gateway_subscription_id, subscription.paid_period_end().date()
        )
        payments.sync_invoice(payment.id)
        payments.apply_period_end(
            subscription.pk, subscription.paid_period_end() + timedelta(minutes=1)
        )
        self.negotiate('50.00')
        self.fake_gateway.update_subscription(
            subscription.gateway_subscription_id,
            value=Decimal('50.00'),
            cycle='monthly',
        )
        self.fake_gateway.set_status(payment.id, 'paid')
        payments.sync_invoice(payment.id)
        self.assertEqual(self.refreshed().period_price, Decimal('50.00'))

    def test_cancellation_clears_every_price(self):
        subscription = self.paid()
        self.negotiate()
        payments.cancel(self.organization)
        payments.apply_period_end(
            subscription.pk, subscription.paid_period_end() + timedelta(minutes=1)
        )
        subscription = self.refreshed()
        self.assertIsNone(subscription.price)
        self.assertIsNone(subscription.period_price)
        self.assertIsNone(subscription.negotiated_price)


class BackfillPricesTestCase(TestCase):
    class Row:
        def __init__(self, **values):
            self.cycle = None
            self.plan = None
            self.price = self.period_price = None
            self.scheduled_plan = self.scheduled_plan_id = self.scheduled_cycle = None
            self.pending_plan = self.pending_plan_id = self.pending_cycle = None
            self.scheduled_price = self.pending_price = None
            self.saved = False
            self.__dict__.update(values)

        def save(self, update_fields):
            self.saved = True

    class Model:
        def __init__(self, rows):
            self.rows = rows
            self.objects = self

        def filter(self, *args):
            return self

        def select_related(self, *args):
            return self

        def iterator(self, chunk_size):
            return iter(self.rows)

    def test_prices_come_from_the_plans(self):
        plan = Plan.objects.get(code='pro')
        monthly = self.Row(
            plan=plan,
            cycle='monthly',
            scheduled_plan=plan,
            scheduled_plan_id=plan.pk,
            scheduled_cycle='annual',
        )
        pending = self.Row(
            plan=plan,
            pending_plan=plan,
            pending_plan_id=plan.pk,
            pending_cycle='annual',
        )
        self.assertEqual(
            backfill_subscription_prices(self.Model([monthly, pending])), 2
        )
        self.assertEqual(monthly.price, Decimal('99.00'))
        self.assertEqual(monthly.period_price, Decimal('99.00'))
        self.assertEqual(monthly.scheduled_price, Decimal('990.00'))
        self.assertIsNone(pending.price)
        self.assertEqual(pending.pending_price, Decimal('990.00'))
        self.assertTrue(monthly.saved)

    def test_filled_and_unpaid_rows_are_left_alone(self):
        OrganizationFactory()
        self.assertEqual(backfill_subscription_prices(Subscription), 0)
